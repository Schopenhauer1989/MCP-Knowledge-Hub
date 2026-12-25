from tests.test_local_api import listening
from tests.test_stdio import configure, publish


def test_diagnose_correct_span_from_original_search_without_a_question(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="hello world")
    with listening(tmp_path) as api:
        search = api.post(
            "search", json={"collection": "demo", "query": "hello"}
        ).json()
        trace_id = search["trace_id"]
        [item] = search["context"]
        saved = api.post(
            f"traces/{trace_id}/feedback",
            json={
                "kind": "correct",
                "evidence_id": item["evidence_id"],
                "span": {"start": 2, "end": 5},
            },
        ).json()
        response = api.get(f"feedback/{saved['feedback_id']}/diagnosis")
        assert response.is_success, response.text
        report = response.json()
        assert report["trace_id"] == trace_id
        assert report["threshold"] == 1
        [segment] = report["segments"]
        assert segment["target"] == saved["ranges"][0]
        stages = segment["stages"]
        assert stages["dense"]["top_k"] == 30
        for name in ("bm25", "fusion", "rerank"):
            assert stages[name]["status"] == "not_executed"
            assert stages[name]["coverage"] is None
        for name in ("dense", "context"):
            stage = stages[name]
            assert stage["status"] == "success"
            assert stage["coverage"] == 1 and stage["first_rank"] == 1
            [hit] = stage["candidates"]
            assert hit["rank"] == 1 and hit["retained"]
            ref = hit["reference"]
            assert (
                api.get(f"evidence/{ref['evidence_id']}").json()["text"]
                == "hello world"
            )


def known_ranking(doc, monkeypatch, stub_cross_encoder):
    from chromadb import Collection

    a, b, c, d = (chunk.id for chunk in doc.chunk_set.chunks)

    def query(self, **kwargs):
        return {"ids": [[a, c, d, b]], "distances": [[0.1, 0.2, 0.3, 0.4]]}

    monkeypatch.setattr(Collection, "query", query)
    stub_cross_encoder(lambda query, batch: [1.0, 2.0, 3.0])
    return a, b, c, d


def test_diagnose_ranks_and_coverage_through_cutoffs_and_merged_context(
    tmp_path, monkeypatch, stub_cross_encoder
):
    from mcp_knowledge_hub.bootstrap import Registry, resolve_config
    from tests.test_context import EXAMPLES
    from tests.test_hybrid import hybrid, routes

    hybrid(
        tmp_path,
        store="chroma",
        routes=routes(4),
        fusion={"top_k": 3},
        reranker={"top_k": 2, "batch_size": 3},
        context={"max_tokens": 4},
    )
    config = resolve_config(
        tmp_path / "config.yaml",
        modules=[EXAMPLES / "rerank.yaml"],
        cli={"ingestion": {"splitter": {"chunk_size": 5, "overlap": 2}}},
        environ={},
    )
    source = tmp_path / "guide.txt"
    source.write_text("abcdefghijklmn")
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
        snapshot = workspace.manifest.active_snapshot("default")
        assert snapshot
        [doc] = snapshot.members
        _, _, c, d = known_ranking(doc, monkeypatch, stub_cross_encoder)
        search = registry.search(workspace, "absent", "default")
    with listening(tmp_path) as api:
        path = f"traces/{search.trace_id}"
        [document] = api.get(path + "/documents").json()["documents"]
        ranges = [
            dict(
                document_id=document["document_id"],
                document_version_id=document["document_version_id"],
                start=start,
                end=end,
            )
            for start, end in [(0, 14), (6, 8), (10, 14)]
        ]
        saved = api.post(
            path + "/feedback", json={"kind": "missing", "ranges": ranges}
        ).json()
        url = f"feedback/{saved['feedback_id']}/diagnosis"
        report = api.get(url).json()
        whole, overlap, tail = [s["stages"] for s in report["segments"]]
        assert whole["dense"]["coverage"] == 1
        assert whole["dense"]["first_rank"] == 4
        assert whole["bm25"]["coverage"] == 0
        assert whole["fusion"]["coverage"] == 13 / 14
        assert whole["fusion"]["first_rank"] is None
        assert whole["fusion"]["top_k"] == 3
        kept, dropped = overlap["fusion"]["candidates"]
        assert kept["rank"] == 2 and kept["retained"]
        assert dropped["rank"] == 4 and not dropped["retained"]
        assert dropped["reason"] == "top_k" and dropped["contributions"] == {
            "dense": 1 / 64
        }
        assert overlap["fusion"]["first_rank"] == 2
        assert overlap["fusion"]["coverage"] == 1
        assert whole["fusion"]["checks"] == ["route_contributions", "fusion_limit"]
        rerank = whole["rerank"]
        assert rerank["coverage"] == 8 / 14 and rerank["top_k"] == 2
        last = rerank["candidates"][-1]
        assert (last["original_rank"], last["rank"], last["retained"]) == (1, 3, False)
        assert rerank["checks"] == ["rerank_order"]
        context = whole["context"]
        assert context["coverage"] == 4 / 14 and context["max_tokens"] == 4
        [group] = context["candidates"]
        assert group["truncated"] and group["reason"] == "max_tokens"
        assert group["rank"] == 1 and set(group["chunk_ids"]) == {c, d}
        assert (
            api.get(f"evidence/{group['reference']['evidence_id']}").json()["text"]
            == "ghij"
        )
        assert context["checks"] == ["context_budget", "merged_ranges"]
        assert overlap["context"]["coverage"] == 1
        assert not overlap["context"]["checks"]
        assert tail["context"]["coverage"] == 0
        assert tail["context"]["checks"] == context["checks"]
        assert api.get(url).json() == report
        relaxed = api.get(url, params={"threshold": 0.5}).json()
        stages = relaxed["segments"][0]["stages"]
        assert stages["dense"]["first_rank"] == 2
        assert stages["fusion"]["first_rank"] == 2
        assert stages["rerank"]["first_rank"] == 2
        assert stages["context"]["first_rank"] is None
        assert api.get(url, params={"threshold": 1.1}).status_code == 422


def test_cli_distinguishes_no_recall_from_expired_sources_and_missing_trace(tmp_path):
    from datetime import UTC, datetime, timedelta

    from mcp_knowledge_hub.observability import TraceHistory
    from tests.test_search_snapshot import cli

    configure(tmp_path)
    publish(tmp_path, guide="original")
    with listening(tmp_path) as api:
        query = {
            "collection": "demo",
            "query": "hello",
            "filters": {"source_key": "unmatched"},
        }
        search = api.post("search", json=query).json()
        path = f"traces/{search['trace_id']}"
        [doc] = api.get(path + "/documents").json()["documents"]
        target = dict(
            document_id=doc["document_id"],
            document_version_id=doc["document_version_id"],
            start=1,
            end=5,
        )
        saved = api.post(
            path + "/feedback", json={"kind": "missing", "ranges": [target]}
        ).json()
        report = api.get(
            f"feedback/{saved['feedback_id']}/diagnosis?threshold=0"
        ).json()
    command = ("feedback", "diagnose", saved["feedback_id"], "--threshold", "0")
    assert cli(tmp_path, *command) == report
    assert report["source_readable"]
    dense = report["segments"][0]["stages"]["dense"]
    assert dense["coverage"] == 0 and dense["first_rank"] is None
    assert dense["checks"] == ["filters", "recall_limit", "index"]
    publish(tmp_path, guide="new")
    publish(tmp_path, guide="latest")
    old = cli(tmp_path, *command)
    assert not old["source_readable"]
    assert old["segments"] == report["segments"]
    configure(tmp_path, allowed=())
    assert cli(tmp_path, *command, code=1) == {"code": "ACCESS_DENIED"}
    configure(tmp_path)
    TraceHistory(tmp_path / "data").cleanup(
        retention_days=1, now=datetime.now(UTC) + timedelta(days=2)
    )
    expired = cli(tmp_path, *command)
    assert expired["status"] == "not_found"
    assert expired["segments"][0]["target"] == target
    for stage in expired["segments"][0]["stages"].values():
        assert stage["status"] == "missing_record"
        assert stage["coverage"] is None and stage["checks"] == []


def test_negative_feedback_on_degraded_compact_mcp_explains_only_server_trace(tmp_path):
    import yaml

    from tests.test_stdio import stdio

    configure(tmp_path)
    publish(tmp_path, guide="private-body")
    profile = tmp_path / "config.yaml"
    data = yaml.safe_load(profile.read_text())
    del data["retrieval"]["routes"]
    profile.write_text(yaml.safe_dump(data))
    with stdio(tmp_path) as mcp, listening(tmp_path) as api:
        search = mcp.call(
            "search_knowledge", mode="compact", query="private-query", collection="demo"
        )
        assert search["status"] == "degraded"
        path = f"traces/{search['trace_id']}"
        [item] = search["results"]
        marks = [
            {"kind": "irrelevant", "evidence_id": item["evidence_id"]},
            {"kind": "no_answer"},
        ]
        for mark in marks:
            saved = api.post(path + "/feedback", json=mark).json()
            url = f"feedback/{saved['feedback_id']}/diagnosis"
            response = api.get(url)
            assert response.is_success
            assert (
                "private-body" not in response.text
                and "private-query" not in response.text
            )
            report = response.json()
            assert report["status"] == "degraded"
            assert report["scope"] == "server_retrieval_only"
            assert not report["segments"]
            stages = report["stages"]
            assert stages["bm25"]["status"] == "failed"
            assert stages["dense"]["status"] == "success"
            assert (
                stages["context"]["candidates"][0]["reference"]["evidence_id"]
                == item["evidence_id"]
            )
            for stage in stages.values():
                assert stage["coverage"] is None and not stage["checks"]
            assert api.delete(f"feedback/{saved['feedback_id']}").is_success
            assert api.get(url).status_code == 404


def test_legacy_trace_with_missing_route_references_cannot_prove_a_miss(tmp_path):
    from mcp_knowledge_hub.observability import TraceHistory
    from tests.test_search_snapshot import cli

    configure(tmp_path)
    publish(tmp_path, guide="hello")
    search = cli(tmp_path, "search", "hello", "--collection", "demo")
    history = TraceHistory(tmp_path / "data")
    [trace] = history.query(trace_id=search["trace_id"])
    for event in trace.events:
        history(
            event.model_copy(
                update={
                    "trace_id": "legacy",
                    "pipeline_trace_id": "legacy",
                    "event_id": f"legacy-{event.seq}",
                    "references": None,
                }
            )
        )
    saved = cli(
        tmp_path, "feedback", "correct", "legacy", search["context"][0]["evidence_id"]
    )
    report = cli(tmp_path, "feedback", "diagnose", saved["feedback_id"])
    stages = report["segments"][0]["stages"]
    assert stages["dense"]["status"] == "missing_record"
    assert stages["dense"]["coverage"] is None and not stages["dense"]["checks"]
    assert stages["context"]["coverage"] == 1
    with listening(tmp_path) as api:
        assert api.delete(f"feedback/{saved['feedback_id']}").is_success
        negative = api.post("traces/legacy/feedback", json={"kind": "no_answer"}).json()
        replay = api.get(f"feedback/{negative['feedback_id']}/diagnosis").json()
        dense = replay["stages"]["dense"]
        assert dense["status"] == "missing_record"
        assert dense["top_k"] == 30
        [candidate] = dense["candidates"]
        assert candidate["rank"] == 1 and candidate["reference"] is None
