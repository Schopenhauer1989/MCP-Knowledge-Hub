import json
from concurrent.futures import ThreadPoolExecutor

from tests.test_local_api import TOKEN, listening
from tests.test_search_snapshot import cli
from tests.test_stdio import configure, publish, stdio


def test_correct_feedback_is_explicit_and_shared_across_restarts(tmp_path):
    configure(tmp_path)
    generation = publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        result = api.post(
            "search", json={"collection": "demo", "query": "hello"}
        ).json()
        trace_id = result["trace_id"]
        [item] = result["context"]
        assert api.get("feedback").json() == []
        mark = {"kind": "correct", "evidence_id": item["evidence_id"]}
        path = f"traces/{trace_id}/feedback"
        response = api.post(path, json=mark)
        assert response.is_success, response.text
        saved = response.json()
        assert saved["snapshot_id"] == generation
        assert saved["collection"] == "demo"
        assert saved["trace_id"] == trace_id
        assert saved["kind"] == "correct"
        assert saved["evidence_id"] == item["evidence_id"]
        assert saved["ranges"] == [
            {
                "document_id": api.get("documents").json()[0]["document_id"],
                "document_version_id": item["document_version_id"],
                "start": 0,
                "end": 11,
            }
        ]
    assert cli(tmp_path, "feedback", "list") == [saved]


def test_only_the_visible_prefix_of_this_result_can_be_marked_correct(tmp_path):
    configure(tmp_path, max_tokens=8)
    publish(tmp_path, guide="hello world " * 20)
    with listening(tmp_path) as api:
        result = api.post(
            "search", json={"collection": "demo", "query": "hello"}
        ).json()
        [item] = result["context"]
        assert item["truncated"]
        end = item["source_ranges"][-1]["end"]
        assert end > 1
        mark = {"kind": "correct", "evidence_id": item["evidence_id"]}
        path = f"traces/{result['trace_id']}/feedback"
        too_long = {**mark, "span": {"start": 0, "end": end + 1}}
        assert api.post(path, json=too_long).status_code == 422
        empty = api.post(
            "search",
            json={
                "collection": "demo",
                "query": "hello",
                "filters": {"source_key": "unmatched"},
            },
        ).json()
        assert (
            api.post(f"traces/{empty['trace_id']}/feedback", json=mark).status_code
            == 404
        )
        assert api.get("feedback").json() == []
        submitted = api.post(path, json=dict(mark, span={"start": 0, "end": 1}))
        assert submitted.is_success
    partial = cli(
        tmp_path,
        "feedback",
        "correct",
        result["trace_id"],
        item["evidence_id"],
        "--span",
        "0",
        "1",
    )
    assert partial == submitted.json()
    [selected] = partial["ranges"]
    assert (selected["start"], selected["end"]) == (0, 1)


def test_concurrent_marks_are_idempotent_and_conflicts_require_correction(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world " * 75, other="welcome " * 100)
    with listening(tmp_path) as api:
        result = api.post(
            "search", json={"collection": "demo", "query": "hello"}
        ).json()
        first, second = result["context"]
        assert len(second["chunk_ids"]) > 1
        path = f"traces/{result['trace_id']}/feedback"
        yes = {"kind": "correct", "evidence_id": first["evidence_id"]}
        no = {"kind": "irrelevant", "evidence_id": second["evidence_id"]}
        with ThreadPoolExecutor(4) as pool:
            responses = list(
                pool.map(lambda mark: api.post(path, json=mark), [yes, no] * 3)
            )
        assert all(r.is_success for r in responses)
        records = api.get("feedback", params={"trace_id": result["trace_id"]}).json()
        assert len(records) == 2
        assert {r.json()["feedback_id"] for r in responses} == {
            r["feedback_id"] for r in records
        }
        assert responses[1].json()["ranges"] == []
        for mark in [dict(yes, kind="irrelevant"), dict(no, kind="correct")]:
            denied = api.post(path, json=mark)
            assert denied.status_code == 409
            assert denied.json() == {"code": "RESULT_FEEDBACK_CONFLICT"}
        assert (
            api.post(path, json=dict(no, span={"start": 0, "end": 1})).status_code
            == 422
        )
        assert api.get("feedback").json() == records


def test_missing_ranges_use_versions_in_the_original_snapshot(tmp_path):
    configure(tmp_path, top_k=2)
    publish(
        tmp_path, guide="hello world", other="welcome", more="你好🌏", intro="intro"
    )
    with listening(tmp_path) as api:
        result = api.post(
            "search", json={"collection": "demo", "query": "hello"}
        ).json()
        trace_id = result["trace_id"]
        hit, other = result["context"]
        path = f"traces/{trace_id}/feedback"
        assert api.post(
            path, json={"kind": "correct", "evidence_id": hit["evidence_id"]}
        ).is_success
        assert api.post(path, json={"kind": "no_answer"}).status_code == 409
        assert api.post(
            path, json={"kind": "irrelevant", "evidence_id": other["evidence_id"]}
        ).is_success
        scope = api.get(f"traces/{trace_id}/documents").json()
        ranges = [
            {
                "document_id": d["document_id"],
                "document_version_id": d["document_version_id"],
                "start": 1,
                "end": 3,
            }
            for d in scope["documents"]
            if d["document_version_id"]
            not in {hit["document_version_id"], other["document_version_id"]}
        ]
        assert len(ranges) == 2
        bad = dict(ranges[0], end=100)
        assert (
            api.post(
                path, json={"kind": "missing", "ranges": [*ranges, bad]}
            ).status_code
            == 422
        )
        assert len(api.get("feedback").json()) == 2
    publish(tmp_path, guide="new", other="version", more="changed", intro="new version")
    arguments = [
        v
        for r in ranges
        for v in ["--range", r["document_id"], r["document_version_id"], "1", "3"]
    ]
    saved = cli(tmp_path, "feedback", "missing", trace_id, *arguments)
    assert saved["kind"] == "missing" and saved["ranges"] == ranges
    with listening(tmp_path) as api:
        assert (
            api.post(path, json={"kind": "missing", "ranges": ranges}).json() == saved
        )
        current = api.get("documents").json()[0]
        new = dict(
            ranges[0],
            document_id=current["document_id"],
            document_version_id=current["document_version_id"],
        )
        assert (
            api.post(path, json={"kind": "missing", "ranges": [new]}).status_code == 404
        )
        assert len(api.get("feedback").json()) == 3


def test_historical_marks_stay_with_the_original_results_after_republication(tmp_path):
    configure(tmp_path)
    generation = publish(tmp_path, guide="hello world", other="welcome")
    with listening(tmp_path) as api:
        query = {"collection": "demo", "query": "hello"}
        result = api.post("search", json=query).json()
        empty = api.post(
            "search", json=dict(query, filters={"source_key": "absent"})
        ).json()
    publish(tmp_path, guide="new", other="changed")
    with listening(tmp_path) as api:
        first, second = result["context"]
        path = f"traces/{result['trace_id']}/feedback"
        whole = {"kind": "correct", "evidence_id": first["evidence_id"]}
        partial = dict(whole, span={"start": 1, "end": 4})
        unrelated = {"kind": "irrelevant", "evidence_id": second["evidence_id"]}
        for mark in [whole, partial, unrelated]:
            saved = api.post(path, json=mark).json()
            assert saved["snapshot_id"] == generation
            assert saved["evidence_id"] == mark["evidence_id"]
        assert len(api.get("feedback").json()) == 3
    negative = cli(tmp_path, "feedback", "no-answer", empty["trace_id"])
    assert negative["kind"] == "no_answer" and negative["snapshot_id"] == generation


def test_no_answer_is_explicit_and_excludes_positive_or_missing_evidence(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        query = {"collection": "demo", "query": "hello"}
        empty = api.post(
            "search", json=dict(query, filters={"source_key": "absent"})
        ).json()
        assert not empty["context"]
        assert api.get("feedback").json() == []
        [doc] = api.get("documents").json()
        span = {
            "document_id": doc["document_id"],
            "document_version_id": doc["document_version_id"],
            "start": 0,
            "end": 2,
        }
        negative = {"kind": "no_answer"}
        missing = {"kind": "missing", "ranges": [span]}
        empty_path = f"traces/{empty['trace_id']}/feedback"
        assert api.post(empty_path, json=missing).is_success
        assert api.post(empty_path, json=negative).status_code == 409
        result = api.post("search", json=query).json()
        evidence = result["context"][0]["evidence_id"]
        path = f"traces/{result['trace_id']}/feedback"
        assert api.post(
            path, json={"kind": "irrelevant", "evidence_id": evidence}
        ).is_success
        assert api.post(path, json=negative).is_success
        assert api.post(path, json=missing).json() == {"code": "NO_ANSWER_CONFLICT"}
        second = api.post("search", json=query).json()
        path = f"traces/{second['trace_id']}/feedback"
        assert api.post(path, json=negative).is_success
        assert api.post(
            path, json={"kind": "correct", "evidence_id": evidence}
        ).json() == {"code": "NO_ANSWER_CONFLICT"}
        assert len(api.get("feedback").json()) == 4
    assert cli(tmp_path, "feedback", "no-answer", empty["trace_id"], code=1) == {
        "code": "NO_ANSWER_CONFLICT"
    }


def test_preview_delete_and_access_checks_keep_feedback_local(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello")
    with listening(tmp_path) as api:
        result = api.post(
            "search", json={"collection": "demo", "query": "hello"}
        ).json()
        evidence_id = result["context"][0]["evidence_id"]
        trace_id = result["trace_id"]
        path = f"traces/{trace_id}/feedback"
        mark = {"kind": "irrelevant", "evidence_id": evidence_id}
        preview = api.post(path, params={"dry_run": "true"}, json=mark).json()
        assert preview["evidence_id"] == evidence_id and "feedback_id" not in preview
        assert api.get("feedback").json() == []
        assert (
            api.post(
                path, headers={"Origin": "https://example.org"}, json=mark
            ).status_code
            == 403
        )
        assert api.post(path, headers={"Cookie": ""}, json=mark).status_code == 401
        saved = api.post(path, json=mark).json()
        delete = "feedback/" + saved["feedback_id"]
        assert (
            api.delete(delete, headers={"Origin": "https://example.org"}).status_code
            == 403
        )
        configure(tmp_path, allowed=())
        assert api.get("feedback").json() == []
        assert api.delete(delete).status_code == 403
        assert api.post(path, json=mark).status_code == 403
    other = tmp_path / "other"
    other.mkdir()
    configure(other)
    assert cli(other, "feedback", "list") == []
    configure(tmp_path)
    with listening(tmp_path) as api:
        assert api.get("feedback").json() == [saved]
        assert api.delete(delete).is_success
        assert api.delete(delete).status_code == 404
        assert api.get("feedback").json() == []
    command = ("feedback", "irrelevant", trace_id, evidence_id)
    assert cli(tmp_path, *command, "--dry-run") == preview
    with listening(tmp_path) as api:
        assert api.get("feedback").json() == []
    second = cli(tmp_path, *command)
    assert saved["feedback_id"] != second["feedback_id"]
    cli(tmp_path, "feedback", "delete", second["feedback_id"])
    assert cli(tmp_path, "feedback", "list") == []


def test_mcp_search_can_be_marked_only_locally_and_exports_stay_redacted(tmp_path):
    configure(tmp_path)
    body = "sensitive-evidence-value"
    query = {"collection": "demo", "query": "private-query-value"}
    publish(tmp_path, guide=body)
    with (
        stdio(tmp_path) as mcp,
        listening(tmp_path) as api,
        listening(tmp_path, "mcp", "--transport", "http") as remote,
    ):
        remote.headers.update(
            {
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer " + TOKEN,
            }
        )
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        tools = remote.post("/mcp", json=request).json()["result"]["tools"]
        assert len(tools) == 7 and tools == mcp.request("tools/list")["tools"]
        assert all(t["annotations"]["readOnlyHint"] for t in tools)
        params = {"name": "search_knowledge", "arguments": query}
        http = remote.post(
            "/mcp", json=dict(request, method="tools/call", params=params)
        ).json()["result"]["structuredContent"]
        direct = mcp.call("search_knowledge", **query)
        assert api.get("feedback").json() == []
        for search in [http, direct]:
            trace_id = search["trace_id"]
            [item] = search["results"]
            assert item["text"] == body
            path = f"traces/{trace_id}/feedback"
            mark = {"kind": "correct", "evidence_id": item["evidence_id"]}
            rejected = api.post(path, json=dict(mark, query=query["query"]))
            assert rejected.status_code == 422 and query["query"] not in rejected.text
            saved = api.post(path, json=mark)
            assert saved.is_success
            assert remote.post("/api/v1/" + path, json=mark).status_code == 404
        records = api.get("feedback").json()
        assert len(records) == 2
    cli(tmp_path, "trace", "export", "traces.jsonl")
    cli(tmp_path, "diagnostics", "export", "--confirm")
    for exported in ["traces.jsonl", "diagnostics.json"]:
        data = (tmp_path / exported).read_text()
        assert all(r["feedback_id"] not in data for r in records)
        for secret in [query["query"], body]:
            assert secret not in data and secret not in json.dumps(records)
