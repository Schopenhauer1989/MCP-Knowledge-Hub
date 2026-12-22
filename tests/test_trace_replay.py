from mcp_knowledge_hub.bootstrap import Registry
from mcp_knowledge_hub.contracts import ContextItem, ContractError, QueryResult
from mcp_knowledge_hub.observability import TraceHistory
from tests.test_ingest_cache import profile


def test_mixed_job_replays_each_document_independently(tmp_path):
    config = profile(tmp_path)
    source = tmp_path / "docs"
    source.mkdir()
    (source / "prior.txt").write_text("same")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, source).status == "published"
        (source / "valid.txt").write_text("same")
        (source / "broken.txt").write_bytes(b"\xff")
        (source / "empty.txt").write_text("")
        report = registry.ingest(workspace, source)
        job = workspace.manifest.job(report.run_id)

    traces = {
        t.trace_id: t for t in TraceHistory(config.workspace).query(run_id=job.run_id)
    }
    assert len(traces) == 5
    assert traces[report.trace_id].status == job.status == "failed"
    docs = {doc.source_key: traces[doc.trace_id] for doc in job.documents}
    outcomes = {}
    for doc in job.documents:
        event = docs[doc.source_key].events[-1]
        progress = event.ingest
        assert progress and progress.document_id == doc.document_id
        assert progress.version_id and progress.version_id == doc.version_id
        assert progress.status == doc.status
        outcomes[doc.source_key] = progress
    assert outcomes["prior.txt"].reason == "unchanged"
    assert outcomes["broken.txt"].failure_stage == "parse"
    assert outcomes["empty.txt"].failure_stage == "split"
    valid = outcomes["valid.txt"]
    assert valid.status == "staged" and valid.failure_stage is None
    assert valid.chunks == valid.written == valid.cache_hits == 1
    durations = {
        e.stage: e.duration_ms for e in docs["valid.txt"].events if e.kind == "success"
    }
    for stage in ("load", "parse", "split"):
        duration = durations[stage]
        assert duration is not None and duration >= 0


def test_search_links_attempts_including_failed_snapshot_to_independent_roots(tmp_path):
    from mcp_knowledge_hub.contracts.execution import PipelineLink

    config = profile(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:

        def attempt(number):
            return registry.search(
                workspace,
                "query",
                "default",
                pipeline=PipelineLink(
                    run_id="batch",
                    parent_run_id="case",
                    attempt=number,
                    variant_id="base",
                ),
            )

        first = attempt(1)
        path = tmp_path / "one.txt"
        path.write_text("body")
        registry.ingest(workspace, path)
        second = attempt(2)
        ordinary = registry.search(workspace, "query", "default")

    history = TraceHistory(config.workspace)
    traces = {t.trace_id: t for t in history.query(run_id="batch")}
    assert set(traces) == {first.trace_id, second.trace_id}
    assert traces[first.trace_id].status == "failed"
    assert traces[second.trace_id].status == "success"
    pipelines = set()
    for number, result in enumerate((first, second), 1):
        events = traces[result.trace_id].events
        start, end = events[0], events[-1]
        assert start.query_length == 5
        assert end.duration_ms is not None and end.duration_ms >= 0
        assert start.span_id == end.span_id
        pipelines.add(start.pipeline_trace_id)
        for event in events:
            assert event.trace_id == result.trace_id
            assert event.pipeline_trace_id == start.pipeline_trace_id != result.trace_id
            assert event.parent_run_id == "case" and event.variant_id == "base"
            assert event.attempt == number
            if number == 2:
                assert (
                    isinstance(second, QueryResult)
                    and event.snapshot_id == second.snapshot_id
                )
            if event.kind != "start":
                begin = next(
                    e
                    for e in events
                    if e.span_id == event.span_id and e.kind == "start"
                )
                assert (
                    start.timestamp
                    <= begin.timestamp
                    <= event.timestamp
                    <= end.timestamp
                )
                assert event.parent_span_id == (
                    None if event.stage == "root" else start.span_id
                )
    assert len(pipelines) == 2
    (trace,) = history.query(trace_id=ordinary.trace_id)
    assert all(e.pipeline_trace_id == ordinary.trace_id for e in trace.events)


def test_fusion_leader_disappears_at_rerank_cutoff(
    tmp_path, monkeypatch, stub_cross_encoder
):
    import pytest
    from chromadb import Collection

    from mcp_knowledge_hub.application.retrieval import read_evidence
    from mcp_knowledge_hub.bootstrap import resolve_config
    from tests.test_context import EXAMPLES
    from tests.test_hybrid import hybrid, routes

    hybrid(
        tmp_path,
        store="chroma",
        routes=routes(2),
        fusion={"top_k": 3},
        reranker={"top_k": 2, "batch_size": 3},
    )
    config = resolve_config(
        tmp_path / "config.yaml", modules=[EXAMPLES / "rerank.yaml"], environ={}
    )
    source = tmp_path / "docs"
    source.mkdir()
    for name, body in zip(
        "ABCD", ("other", "match", "match more", "match much longer here"), strict=True
    ):
        (source / f"{name}.txt").write_text(body)

    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
        snapshot = workspace.manifest.active_snapshot("default")
        assert snapshot
        ids = {
            m.document.source_key[0]: m.chunk_set.chunks[0].id for m in snapshot.members
        }

        def query(self, **kwargs):
            return {"ids": [[ids["A"], ids["B"]]], "distances": [[0.1, 0.6]]}

        monkeypatch.setattr(Collection, "query", query)
        stub_cross_encoder(lambda query, batch: [1.0, 2.0, 3.0])
        result = registry.search(workspace, "match", "default")
        assert isinstance(result, QueryResult)
        (trace,) = TraceHistory(config.workspace).query(trace_id=result.trace_id)
        ends = {e.stage: e for e in trace.events if e.kind == "success"}
        for stage, names in (("dense", "AB"), ("bm25", "BC")):
            event = ends[stage]
            progress = getattr(event, stage)
            assert event.component_id == stage and event.component_version
            assert event.top_k == progress.candidate_count == 2
            assert event.filter_sources == {"collection_id": "request"}
            assert [(hit.chunk_id, hit.rank) for hit in progress.hits] == [
                (ids[n], i) for i, n in enumerate(names, 1)
            ]
            assert event.references and set(event.references) == {ids[n] for n in names}
        dense = ends["dense"].dense
        assert dense
        assert (dense.minimum, dense.median, dense.maximum) == pytest.approx(
            (0.4, 0.65, 0.9)
        )
        assert ends["fusion"].top_k == 3
        fused = ends["fusion"].fusion
        assert fused
        leader = fused[0]
        assert leader.chunk_id == ids["B"]
        assert leader.contributions == {"dense": 1 / 62, "bm25": 1 / 61}
        ranked = ends["rerank"].rerank
        assert ranked and ranked.top_k == 2
        dropped = ranked.hits[-1]
        assert (
            dropped.chunk_id,
            dropped.original_rank,
            dropped.rank,
            dropped.drop_reason,
        ) == (ids["B"], 1, 3, "top_k")
        assert ids["B"] not in {c.chunk_id for c in result.candidates}
        refs = ends["dense"].references
        assert refs
        ref = refs[ids["B"]]
        item = read_evidence(workspace, ref.evidence_id, None)
        assert isinstance(item, ContextItem)
        assert item.text == "match"
        assert (
            item.document_version_id == ref.document_version_id
            and item.source_ranges == ref.source_ranges
        )


def test_trace_replays_only_the_visible_prefix_and_reauthorizes_readback(tmp_path):
    from mcp_knowledge_hub.application.retrieval import read_evidence
    from tests.test_context import profile as context_profile

    config = context_profile(tmp_path, splitter={"chunk_size": 5, "overlap": 2})
    path = tmp_path / "docs"
    path.mkdir()
    file = path / "secret.txt"
    file.write_text("甲乙丙丁戊己庚辛壬癸")
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, path)
        result = registry.search(workspace, "甲", "default", max_tokens=4)
        assert isinstance(result, QueryResult)
        (item,) = result.context
        history = TraceHistory(config.workspace)
        (trace,) = history.query(trace_id=result.trace_id)
        (progress,) = (e.context for e in trace.events if e.context)
        (hit,) = progress.hits
        assert hit.chunk_ids == item.chunk_ids and len(hit.chunk_ids) == 3
        assert hit.omitted_chunk_ids == item.chunk_ids[-1:]
        assert hit.truncated and hit.reason == "max_tokens" and hit.tokens_used == 4
        ref = hit.reference
        assert ref
        assert ref.evidence_id == item.evidence_id
        assert ref.source_ranges == item.source_ranges
        assert [(span.start, span.end) for span in ref.source_ranges] == [(0, 4)]
        assert read_evidence(workspace, ref.evidence_id, None) == item
        denied = read_evidence(workspace, ref.evidence_id, [])
        assert isinstance(denied, ContractError)
        assert (denied.code, denied.safe_message) == ("ACCESS_DENIED", "原文不可用")
        file.unlink()
        registry.ingestion(workspace).sync(path, "default", dry_run=False)
        file.write_text("new")
        registry.ingest(workspace, path)
        gone = read_evidence(workspace, ref.evidence_id, None)
        assert isinstance(gone, ContractError)
        assert (gone.code, gone.safe_message) == ("EVIDENCE_UNAVAILABLE", "原文不可用")
        assert history.query(trace_id=result.trace_id) == [trace]
        assert (
            "甲乙" not in trace.model_dump_json()
            and "secret.txt" not in trace.model_dump_json()
        )


def test_local_debug_search_is_independently_authorized_and_expires(tmp_path):
    from datetime import timedelta

    from mcp_knowledge_hub.contracts.execution import PipelineLink
    from mcp_knowledge_hub.observability import LocalDebug

    config = profile(tmp_path)
    path = tmp_path / "input.txt"
    path.write_text("body")
    clock = [1]
    debug = LocalDebug(
        ttl=timedelta(seconds=2), allow_query_text=True, monotonic=lambda: clock[0]
    )
    limited = LocalDebug(ttl=timedelta(seconds=5), monotonic=lambda: clock[0])
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, path)
        for capture in (limited, debug):
            result = registry.search(workspace, "private", "default", debug=capture)
            detail = capture.get(result.trace_id)
            assert detail and detail.query_text == (
                "private" if capture is debug else None
            )
        linked = registry.search(
            workspace,
            "bearer secret",
            "default",
            debug=debug,
            pipeline=PipelineLink(
                run_id="batch",
                parent_run_id="secret-123",
                variant_id="sk-example",
                attempt=1,
            ),
        )
        blocked = debug.get(linked.trace_id)
        assert blocked and blocked.query_text is None
        clock[0] = 3
        assert debug.get(result.trace_id) is None
        history = TraceHistory(config.workspace)
        export = tmp_path / "trace.jsonl"
        history.export_jsonl(export)
        payload = export.read_text()
        for sentinel in ("private", "secret", "sk-example", "bearer"):
            assert sentinel not in payload


def test_legacy_history_does_not_invent_document_state(tmp_path):
    import json

    events = [
        {
            "trace_id": "old",
            "event_id": f"old-{seq}",
            "seq": seq,
            "span_id": "doc",
            "stage": "ingest",
            "kind": kind,
            "timestamp": "2026-12-20T00:00:00Z",
            "ingest": {"document_id": "d" * 64},
        }
        for seq, kind in enumerate(("start", "failed"), 1)
    ]
    (tmp_path / "events.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events)
    )
    (trace,) = TraceHistory(tmp_path).query(trace_id="old")
    assert trace.status == "failed"
    progress = trace.events[-1].ingest
    assert progress and progress.status is None
