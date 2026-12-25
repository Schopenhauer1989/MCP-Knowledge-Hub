import json
import subprocess
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from threading import Event, Thread

import pytest
import yaml

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import ContractError
from mcp_knowledge_hub.observability import TraceHistory
from mcp_knowledge_hub.observability.events import read_trace
from tests.redaction import SENTINEL, assert_redacted
from tests.test_basic_rag import citation, reply
from tests.test_stdio import configure, publish, stdio, wait_for_active


@pytest.fixture
def chat(tmp_path):
    calls = []

    def answer(prompt):
        evidence = prompt["evidence"]
        if "source_ranges" in evidence[0]:
            return {"answer": "Tokyo", "citations": list(map(citation, evidence))}
        return {
            "sufficient": True,
            "missing_aspects": [],
            "evidence_ids": [item["evidence_id"] for item in evidence],
            "suggested_query": None,
        }

    class Handler(BaseHTTPRequestHandler):
        respond = staticmethod(answer)

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = json.loads(body["messages"][-1]["content"])
            calls.append(prompt)
            result = self.respond(prompt)
            self.send_response(200)
            self.end_headers()
            try:
                self.wfile.write(reply(None, content=json.dumps(result)).content)
            except BrokenPipeError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        configure(tmp_path, top_k=1)
        path = tmp_path / "config.yaml"
        profile = yaml.safe_load(path.read_text())
        profile["features"].update(agent=True, generation=True)
        profile["active"]["llm"] = "chat"
        profile["providers"]["llm"] = {
            "chat": {
                "provider": "ollama",
                "endpoint": f"http://127.0.0.1:{server.server_port}/v1",
                "model_ref": "fixture",
            }
        }
        path.write_text(yaml.safe_dump(profile))
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield calls, Handler, answer
        finally:
            server.shutdown()
            thread.join()


def memory_config(tmp_path):
    return resolve_config(
        tmp_path / "config.yaml",
        cli={
            "workspace": str(tmp_path / "data"),
            "providers": {"vector_store": {"isolated": {"provider": "memory"}}},
        },
    )


def test_stdio_ask_sufficient(tmp_path, chat):
    calls, _, _ = chat
    publish(tmp_path, guide="Tokyo is in Japan")
    with stdio(tmp_path) as client:
        assert "ask_knowledge" in [
            tool["name"] for tool in client.request("tools/list")["tools"]
        ]
        result = client.call("search_knowledge", query="Tokyo", collection="demo")
        assert result["results"] and not calls
        assert all(
            e.agent is None
            for e in read_trace(str(tmp_path / "data"), result["trace_id"]).events
        )
        answer = client.call("ask_knowledge", question="Tokyo", collection="demo")
        assert len(calls) == 2 and answer["status"] == "complete"
        assert answer["answer"] == "Tokyo" and answer["missing_aspects"] == []
        assert "events" not in answer
        (cite,) = answer["citations"]
        assert cite["evidence_id"] == result["results"][0]["evidence_id"]
        (span,) = cite["source_ranges"]
        original = client.call(
            "read_document",
            document_id=cite["document_id"],
            document_version_id=cite["document_version_id"],
            start=span["start"],
            end=span["end"],
        )
        assert original["text"] == "Tokyo is in Japan"


def gap(prompt, query):
    return {
        "sufficient": False,
        "evidence_ids": [prompt["evidence"][0]["evidence_id"]],
        "missing_aspects": [query],
        "suggested_query": query,
    }


def test_stdio_supplement_reassesses_union_and_traces_both_searches(tmp_path, chat):
    calls, handler, answer = chat
    publish(tmp_path, first="Tokyo", second="Osaka")
    handler.respond = staticmethod(
        lambda prompt: gap(prompt, "Osaka") if len(calls) == 1 else answer(prompt)
    )
    with stdio(tmp_path) as client:
        result = client.call("ask_knowledge", question="Tokyo", collection="demo")
        assert result["status"] == "complete" and len(calls) == 3
        assert [[i["text"] for i in p["evidence"]] for p in calls] == [
            ["Tokyo"],
            ["Tokyo", "Osaka"],
            ["Tokyo", "Osaka"],
        ]
        assert len(result["citations"]) == 2
        for cite in result["citations"]:
            (span,) = cite["source_ranges"]
            original = client.call(
                "read_document",
                document_id=cite["document_id"],
                document_version_id=cite["document_version_id"],
                start=span["start"],
                end=span["end"],
            )
            assert original["text"] in ("Tokyo", "Osaka")
    trace = read_trace(str(tmp_path / "data"), result["trace_id"])
    assert trace.status == "success"
    contexts = [e for e in trace.events if e.context]
    assert [e.attempt for e in contexts] == [1, 2]
    assert len({e.pipeline_trace_id for e in contexts}) == 2
    assert all(
        e.pipeline_trace_id
        and e.variant_id
        and trace.run_id
        and e.parent_run_id == trace.run_id
        for e in contexts
    )
    assert {e.attempt for e in trace.events if e.dense} == {1, 2}
    assert any(
        e.agent and e.agent.rewrite_chars == 5 and len(e.agent.gaps) == 1
        for e in trace.events
    )
    end = trace.events[-1].agent
    assert end and end.reason == "COMPLETE" and end.searches == 2
    assert list(end.citations) == [c["evidence_id"] for c in result["citations"]]


def test_stdio_stops_on_repeat_or_missing_support(tmp_path, chat):
    calls, handler, answer = chat
    publish(tmp_path, first="Tokyo", second="Osaka")

    def incomplete(prompt):
        if "source_ranges" in prompt["evidence"][0]:
            return answer(prompt)
        return gap(prompt, "Osaka")

    handler.respond = staticmethod(incomplete)
    with stdio(tmp_path) as client:

        def ask(**kwargs):
            calls.clear()
            result = client.call(
                "ask_knowledge", collection="demo", question="Tokyo", **kwargs
            )
            final = (
                read_trace(str(tmp_path / "data"), result["trace_id"]).events[-1].agent
            )
            assert final and final.status == result["status"]
            return result, final

        result, final = ask()
        assert result["status"] == "partial" and result["missing_aspects"] == ["Osaka"]
        assert final.searches == 2 and final.reason == "PARTIAL" and len(calls) == 3
        assert [i["text"] for i in calls[-1]["evidence"]] == ["Tokyo"]
        result, final = ask(policy="strict")
        assert result["status"] == "insufficient" and result["missing_aspects"] == [
            "Osaka"
        ]
        assert not result["answer"] and not result["citations"] and len(calls) == 2
        result, final = ask(filters={"source_key": "absent"})
        assert result["status"] == "insufficient" and not calls
        result, final = ask(filters={"source_key": "first.txt"})
        assert result["status"] == "partial" and final.reason == "NO_NEW_EVIDENCE"
        assert final.searches == 2 and len(calls) == 2
        handler.respond = staticmethod(
            lambda p: gap(p, " tokyo ") if len(calls) == 1 else answer(p)
        )
        result, final = ask()
        assert result["status"] == "partial" and final.reason == "REPEATED_QUERY"
        assert final.searches == 1 and len(calls) == 2

        handler.respond = staticmethod(
            lambda p: gap(p, "2024-01-01") if len(calls) == 1 else answer(p)
        )
        result, final = ask(filters={"source_key": "first.txt"})
        assert result["missing_aspects"] == ["2024-01-01"]

        def conflict(prompt):
            if len(calls) == 1:
                return gap(prompt, "Osaka")
            return {
                "sufficient": False,
                "evidence_ids": [],
                "conflicting_ids": [i["evidence_id"] for i in prompt["evidence"]],
                "missing_aspects": [],
                "suggested_query": None,
            }

        handler.respond = staticmethod(conflict)
        result, final = ask()
        assert result["status"] == "conflicting" and final.reason == "CONFLICTING"
        assert (
            not result["answer"] and len(result["citations"]) == 2 and len(calls) == 2
        )


def test_stdio_ask_revocation_during_assessment_keeps_diagnostic_only(tmp_path, chat):
    calls, handler, _ = chat
    publish(tmp_path, first="Tokyo", second="Osaka")

    def revoke(prompt):
        path = tmp_path / "config.yaml"
        profile = yaml.safe_load(path.read_text())
        profile["retrieval"]["allowed_collections"] = []
        path.write_text(yaml.safe_dump(profile))
        return gap(prompt, "Osaka")

    handler.respond = staticmethod(revoke)
    with stdio(tmp_path) as client:
        error = client.call(
            "ask_knowledge", collection="demo", question="Tokyo", error="ACCESS_DENIED"
        )
    assert len(calls) == 1 and "Tokyo" not in str(error)
    trace = read_trace(str(tmp_path / "data"), error["trace_id"])
    assert trace.status == "failed"
    end = trace.events[-1].agent
    assert end and end.reason == "ACCESS_DENIED" and end.searches == 1


def test_disconnect_cancels_model_and_prevents_supplement(tmp_path, chat):

    calls, handler, _ = chat
    publish(tmp_path, first="Tokyo", second="Osaka")
    started = Event()
    release = Event()

    def wait(prompt):
        started.set()
        release.wait(5)
        return gap(prompt, "Osaka")

    handler.respond = staticmethod(wait)
    try:
        with stdio(tmp_path):
            with stdio(tmp_path) as client:
                client.send(
                    "tools/call",
                    name="ask_knowledge",
                    arguments={"question": "Tokyo", "collection": "demo"},
                )
                assert started.wait(5)
            wait_for_active(tmp_path, 0)
    finally:
        release.set()
    (trace,) = TraceHistory(tmp_path / "data").query(component="agent")
    assert trace.status == "cancelled" and len(calls) == 1
    end = trace.events[-1].agent
    assert end and end.reason == "CANCELLED" and end.searches == 1


@pytest.mark.parametrize("delete", [False, True])
def test_snapshot_changes_between_searches(tmp_path, chat, delete):

    calls, handler, answer = chat
    handler.respond = staticmethod(
        lambda p: gap(p, "Osaka") if len(calls) == 1 else answer(p)
    )
    folder = tmp_path / "docs"
    folder.mkdir()
    first = folder / "one.txt"
    second = folder / "two.txt"
    first.write_text("Tokyo")
    second.write_text("Osaka")
    config = memory_config(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        original = registry.ingest(workspace, folder, "demo")
        updates = []

        def publish_new(event):
            if event.stage == "assess" and event.kind == "success" and not updates:
                if delete:
                    first.unlink()
                    report = registry.ingestion(workspace).sync(
                        folder, "demo", dry_run=False
                    )
                else:
                    second.write_text("replacement")
                    report = registry.ingest(workspace, folder, "demo")
                updates.append(report.status)

        result = registry.ask_agent(workspace, "Tokyo", "demo", (publish_new,))
        assert updates == ["published"]
        trace = read_trace(config.workspace, result.trace_id)
        assert {e.snapshot_id for e in trace.events if e.context} == {
            original.generation
        }
        if delete:
            assert (
                isinstance(result, ContractError)
                and result.code == "EVIDENCE_UNAVAILABLE"
            )
            assert len(calls) == 1 and trace.status == "failed"
        else:
            assert (
                not isinstance(result, ContractError)
                and result.decision.status == "complete"
            )
            assert [e["text"] for e in calls[-1]["evidence"]] == ["Tokyo", "Osaka"]
            for cite in result.citations:
                item = read_evidence(workspace, cite.evidence_id, ["demo"])
                assert (
                    not isinstance(item, ContractError)
                    and item.source_ranges == cite.source_ranges
                )


def test_supplement_keeps_original_filters_when_caller_mutates_input(tmp_path, chat):
    calls, handler, answer = chat
    filters = {"source_key": "one.txt"}

    def assess(prompt):
        if len(calls) == 1:
            filters.clear()
            return gap(prompt, "Osaka")
        return answer(prompt)

    handler.respond = staticmethod(assess)
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "one.txt").write_text("Tokyo")
    (folder / "two.txt").write_text("Osaka")
    with (
        Registry(memory_config(tmp_path)) as registry,
        registry.workspace() as workspace,
    ):
        registry.ingest(workspace, folder, "demo")
        result = registry.ask_agent(workspace, "Tokyo", "demo", filters=filters)
        assert not isinstance(result, ContractError)
        assert len(result.retrievals) == 2 and not filters
        assert {item.text for r in result.retrievals for item in r.context} == {"Tokyo"}
        assert all(e["text"] == "Tokyo" for p in calls for e in p["evidence"])


def test_evaluate_uses_visible_union_for_agent_coverage(tmp_path, chat):

    calls, handler, answer = chat
    path = tmp_path / "config.yaml"
    profile = yaml.safe_load(path.read_text())
    profile["ingestion"] = {"splitter": {"chunk_size": 5, "overlap": 2}}
    profile["retrieval"].update(context={"max_tokens": 4})
    profile["retrieval"]["routes"][0]["top_k"] = 1
    path.write_text(yaml.safe_dump(profile))
    generation = publish(tmp_path, guide="abcdefgh")
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "alias": {
                    "relative_path": "guide.txt",
                    "normalized_sha256": sha256(b"abcdefgh").hexdigest(),
                }
            }
        )
    )

    def judge(prompt):
        if prompt["question"] == "malformed":
            return {"error": SENTINEL}
        if (
            len(prompt["evidence"]) == 1
            and "source_ranges" not in prompt["evidence"][0]
        ):
            return gap(prompt, "defgh" if prompt["question"] == "abcde" else "abcde")
        return answer(prompt)

    handler.respond = staticmethod(judge)
    queries = [("gain", "abcde"), ("duplicate", "abcde?")]
    rows = [
        {
            "query": query,
            "id": key,
            "answerable": True,
            "reference_answer": SENTINEL,
            "evidence": [
                {"document_version_id": "alias", "start_char": 0, "end_char": 8}
            ],
        }
        for key, query in queries
    ]
    rows.append(
        {
            "id": "unanswerable",
            "query": "unknown",
            "answerable": False,
            "user_filters": {"source_key": "absent"},
        }
    )
    rows.append({"id": "invalid", "query": "malformed", "answerable": False})
    (tmp_path / "cases.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows)
    )
    report = json.loads(
        subprocess.check_output(
            [
                "knowledge-hub",
                "evaluate",
                "--dataset",
                "cases.jsonl",
                "--manifest",
                "manifest.json",
                "--collection",
                "demo",
            ],
            cwd=tmp_path,
        )
    )
    assert report["snapshot_id"] == generation
    assert_redacted(report, calls)
    assert len(calls) == 6
    assert report["cases"]["invalid"]["status"] == "degraded"
    assert report["quality_exclusions"]["invalid"] == "strict_routes"
    assert report["metrics"]["custom.answer.abstention_rate"]["case_values"] == {
        "unanswerable": 1
    }
    assert "agent_coverage" not in report["cases"]["unanswerable"]
    for key, expected in [("gain", 7 / 8), ("duplicate", 4 / 8)]:
        case = report["cases"][key]
        assert case["agent_coverage"] == {
            "initial": 4 / 8,
            "final": expected,
            "delta": expected - 4 / 8,
        }
        assert case["truncated"] and case["tokens_used"] == 8
        trace = read_trace(str(tmp_path / "data"), case["trace_id"])
        assert trace.run_id == report["run_id"] and trace.status == "success"
        contexts = [e.context for e in trace.events if e.context]
        assert len(contexts) == 2
        refs = {
            h.reference.evidence_id for c in contexts for h in c.hits if h.reference
        }
        end = trace.events[-1].agent
        assert end and set(end.citations) == refs
        assert (
            report["metrics"]["custom.context.evidence.evidence_coverage"][
                "case_values"
            ][key]
            == expected
        )

    (tmp_path / "report.json").write_text(json.dumps(report))
    summary = json.loads(
        subprocess.check_output(
            ["knowledge-hub", "diagnose", "report.json"], cwd=tmp_path
        )
    )
    assert summary["n_valid"] == 2 and summary["counts"] == {"insufficient": 2}
    [segment] = summary["cases"]["gain"]["diagnosis"]["segments"]
    assert segment["stages"]["context"]["coverage"] == 7 / 8
    assert len(calls) == 6


def test_basic_without_agent(tmp_path, chat, monkeypatch):

    monkeypatch.chdir(tmp_path)
    calls, _, _ = chat
    path = tmp_path / "config.yaml"
    profile = yaml.safe_load(path.read_text())
    profile["features"]["generation"] = False
    path.write_text(yaml.safe_dump(profile))

    def disabled(reason):
        proc = subprocess.run(
            ["knowledge-hub", "doctor"], capture_output=True, text=True
        )
        assert proc.returncode == 2 and reason in json.loads(proc.stdout)["error"]

    disabled("features.generation")
    profile["features"]["generation"] = True
    path.write_text(yaml.safe_dump(profile))
    if find_spec("mcp_knowledge_hub_agent") is None:
        disabled("install")
    profile["features"]["agent"] = False
    path.write_text(yaml.safe_dump(profile))
    publish(tmp_path, guide="Tokyo")
    pure = json.loads(
        subprocess.check_output(
            ["knowledge-hub", "search", "Tokyo", "--collection", "demo"]
        )
    )
    assert pure["context"][0]["text"] == "Tokyo"
    config = resolve_config(path)
    with Registry(config) as registry, registry.workspace() as workspace:
        basic = registry.ask(workspace, "Tokyo", "demo")
        assert not isinstance(basic, ContractError) and basic.answer == "Tokyo"
        assert basic.citations[0].evidence_id == pure["context"][0]["evidence_id"]
    with stdio(tmp_path) as client:
        assert len(client.request("tools/list")["tools"]) == 7
        client.call(
            "ask_knowledge", question="Tokyo", collection="demo", error="UNKNOWN_TOOL"
        )
        hit = client.call("search_knowledge", query="Tokyo", collection="demo")
        assert hit["results"][0]["text"] == "Tokyo"
    assert len(calls) == 1
    for root in [basic.trace_id, pure["trace_id"], hit["trace_id"]]:
        trace = read_trace(config.workspace, root)
        assert trace.status == "success" and all(e.agent is None for e in trace.events)


def test_stdio_ask_requires_explicit_permission(tmp_path, chat):
    path = tmp_path / "config.yaml"
    profile = yaml.safe_load(path.read_text())
    del profile["mcp"]
    path.write_text(yaml.safe_dump(profile))
    with stdio(tmp_path) as client:
        assert len(client.request("tools/list")["tools"]) == 7
        client.call(
            "ask_knowledge", question="Tokyo", collection="demo", error="UNKNOWN_TOOL"
        )
    assert not chat[0]


def test_stdio_redacts_credential_echo_even_with_valid_citations(tmp_path, chat):
    calls, handler, answer = chat
    publish(tmp_path, first="private-body")

    def echo(prompt):
        response = answer(prompt)
        if "answer" in response:
            response["answer"] = prompt["question"]
        return response

    handler.respond = staticmethod(echo)
    with stdio(tmp_path) as client:
        result = client.call("ask_knowledge", question=SENTINEL, collection="demo")
        assert len(calls) == 2 and result["citations"]
        assert result["answer"] == "[redacted]"
        plain = "Tokenizer 使用 512 Token"
        assert (
            client.call("ask_knowledge", question=plain, collection="demo")["answer"]
            == plain
        )
    trace = read_trace(str(tmp_path / "data"), result["trace_id"])
    assert_redacted(result, trace, (tmp_path / "data/events.jsonl").read_text())


def test_stdio_hides_secrets_in_failed_and_unanswered_calls(tmp_path, chat):

    calls, handler, _ = chat
    publish(tmp_path, first="private-body")
    handler.respond = staticmethod(lambda _: {"error": SENTINEL})
    with stdio(tmp_path) as client:
        args = dict(question=SENTINEL, collection="demo")
        client.call("ask_knowledge", **args, run_id=SENTINEL, error="INVALID_ARGUMENT")
        client.call("ask_knowledge", **args, filters={"source_key": SENTINEL})
        result = client.call("ask_knowledge", **args)
        assert result["status"] == "insufficient"
        assert result["degraded"] is True
        assert len(calls) == 1
        handler.respond = staticmethod(
            lambda p: (
                {
                    "sufficient": True,
                    "missing_aspects": [],
                    "suggested_query": None,
                    "evidence_ids": [p["evidence"][0]["evidence_id"]],
                }
                if len(calls) == 2
                else {"answer": SENTINEL, "citations": []}
            )
        )
        error = client.call("ask_knowledge", **args, error="MODEL_FAILED")
    assert_redacted(result, error)
    trace = read_trace(str(tmp_path / "data"), error["trace_id"])
    assert trace.status == "failed"
    last = trace.events[-1].agent
    assert last and last.status == "error" and last.reason == "MODEL_FAILED"
    assert error["status"] == "error"
    assert_redacted(
        trace,
        (tmp_path / "data/events.jsonl").read_text(),
        sentinels=(SENTINEL, "private-body", "Assess support", "Answer the question"),
    )


@pytest.mark.parametrize("revoke", ["collection", "version"])
def test_revocation_at_root_success_blocks_delivery_and_appends_failure(
    tmp_path, chat, revoke
):
    config = memory_config(tmp_path)
    folder = tmp_path / "docs"
    folder.mkdir()
    path = folder / "one.txt"
    path.write_text("Tokyo")
    allowed = {"demo"}
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, folder, "demo")

        def on_success(event):
            if event.stage == "agent" and event.kind == "success":
                if revoke == "collection":
                    allowed.clear()
                else:
                    path.unlink()
                    registry.ingestion(workspace).sync(folder, "demo", dry_run=False)

        result = registry.ask_agent(
            workspace, "Tokyo", "demo", (on_success,), authorized=allowed.__contains__
        )
        assert isinstance(result, ContractError)
        assert result.code == (
            "ACCESS_DENIED" if revoke == "collection" else "EVIDENCE_UNAVAILABLE"
        )
        trace = read_trace(config.workspace, result.trace_id)
        assert trace.status == "failed"
        success, failure = trace.events[-2:]
        assert success.kind == "success" and success.span_id == failure.span_id
        assert failure.agent
        assert failure.agent.reason == result.code and not failure.agent.citations


def test_subscriber_failure_does_not_change_answer_or_export_content(
    tmp_path, chat, caplog
):

    config = memory_config(tmp_path)
    path = tmp_path / "one.txt"
    path.write_text("private-body")
    events = []

    def fail(event):
        events.append(event)
        if event.stage == "context":
            raise RuntimeError(SENTINEL)

    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, path, "demo")
        ok = registry.ask_agent(workspace, SENTINEL, "demo")
        broken = registry.ask_agent(workspace, SENTINEL, "demo", (fail,))
        assert not isinstance(ok, ContractError) and not isinstance(
            broken, ContractError
        )
        assert (
            ok.answer == broken.answer == "Tokyo" and ok.citations == broken.citations
        )
    history = TraceHistory(config.workspace)
    (trace,) = history.query(trace_id=broken.trace_id)
    assert trace.status == "incomplete" and "subscriber failed" in caplog.text
    export = tmp_path / "export.jsonl"
    assert history.export_jsonl(export, trace_id=broken.trace_id) == len(events) > 0
    assert_redacted(
        events,
        trace,
        export.read_text(),
        caplog.text,
        (tmp_path / "data/events.jsonl").read_text(),
        sentinels=(
            SENTINEL,
            "private-body",
            "Tokyo",
            "Assess support",
            "Answer the question",
        ),
    )
