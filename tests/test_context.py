from contextlib import nullcontext
from pathlib import Path

import yaml

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import QueryResult
from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE
from mcp_knowledge_hub.plugins import cross_encoder

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def profile(root, *, rerank=False, splitter=None, **retrieval):
    data = yaml.safe_load(DEFAULT_PROFILE)
    data["workspace"] = str(root / "workspace")
    data["retrieval"] = retrieval
    if splitter:
        data["ingestion"] = {"splitter": splitter}
    path = root / "config.yaml"
    path.write_text(yaml.safe_dump(data))
    return resolve_config(
        path, modules=[EXAMPLES / "rerank.yaml"] if rerank else [], environ={}
    )


def test_search_exposes_ranked_candidates_and_visible_evidence_on_one_snapshot(
    tmp_path, monkeypatch
):
    source = tmp_path / "docs"
    source.mkdir()
    (source / "a.txt").write_text("match")
    (source / "b.txt").write_text("other")
    monkeypatch.setattr(
        cross_encoder,
        "load",
        lambda cache: nullcontext(lambda query, batch: [0.0, 1.0]),
    )
    for enabled in (False, True):
        config = profile(tmp_path, rerank=enabled, context={"top_k": 1})
        with Registry(config) as registry, registry.workspace() as workspace:
            report = registry.ingest(workspace, source)
            result = registry.search(workspace, "match", "default")
            assert isinstance(result, QueryResult)
            ranked = result.retrieval
            visible = result.context_result
            assert ranked.trace_id == visible.trace_id == result.trace_id
            assert ranked.snapshot_id == visible.snapshot_id == report.generation
            first, second = ranked.candidates
            assert (first.stage_rank, second.stage_rank) == (1, 2)
            (item,) = visible.items
            assert item.chunk_ids == (first.chunk_id,)
            assert item.text == ("other" if enabled else "match")
            if enabled:
                assert first.extensions["rerank"]["original_rank"] == 2
            else:
                assert first.route_ranks == {"dense": 1, "bm25": 1}


def test_transitive_overlap_counts_once_per_source_and_roundtrips_after_republish(
    tmp_path,
):

    text = "甲乙丙丁戊己庚辛壬癸"
    source = tmp_path / "input"
    source.mkdir()
    for name in ("a.txt", "b.txt"):
        (source / name).write_text(text)
    config = profile(tmp_path, splitter={"chunk_size": 5, "overlap": 2})
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
        result = registry.search(workspace, "庚辛", "default")
        assert isinstance(result, QueryResult)
        assert len(result.candidates) == 6
        first, second = result.context_result.items
        assert first.chunk_ids[0] == result.candidates[0].chunk_id
        assert first.document_version_id != second.document_version_id
        assert {first.title, second.title} == {"a.txt", "b.txt"}
        assert set(first.chunk_ids + second.chunk_ids) == {
            c.chunk_id for c in result.candidates
        }
        (source / "a.txt").write_text("new")
        registry.ingest(workspace, source)
        for item in (first, second):
            assert len(item.chunk_ids) == 3
            assert item.text == text
            assert [(s.start, s.end) for s in item.source_ranges] == [(0, 10)]
            assert read_evidence(workspace, item.evidence_id, None) == item


def test_local_token_budget_clips_original_codepoints_across_blocks_and_roundtrips(
    tmp_path, local_model
):

    source = tmp_path / "notes.md"
    source.write_bytes("# 指南\r\n## Cafe\u0301\r\n中文🙂 hello 世界\r\n".encode())
    config = resolve_config(
        local_model,
        environ={},
        cli={
            "workspace": str(tmp_path / "workspace"),
            "retrieval": {"context": {"max_tokens": 7}},
        },
    )
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
        result = registry.search(workspace, "中文 hello 世界", "default")
        assert isinstance(result, QueryResult)
        (item,) = result.context_result.items
        assert item.text == "## Café\n中文🙂 hello"
        assert item.truncated
        assert result.context_result.tokens_used == 7
        assert [(s.start, s.end) for s in item.source_ranges] == [(5, 13), (13, 22)]
        assert read_evidence(workspace, item.evidence_id, None) == item


def test_reranked_disjoint_windows_do_not_cite_the_missing_middle(
    tmp_path, monkeypatch
):

    source = tmp_path / "sample.txt"
    source.write_text("甲乙丙丁戊己庚辛壬癸")
    config = profile(
        tmp_path,
        rerank=True,
        reranker={"top_k": 2},
        splitter={"chunk_size": 5, "overlap": 2},
    )
    scores = {"甲乙丙丁戊": 1.0, "丁戊己庚辛": 0.0, "庚辛壬癸": 2.0}
    monkeypatch.setattr(
        cross_encoder,
        "load",
        lambda cache: nullcontext(lambda query, batch: [scores[t] for t in batch]),
    )
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
        result = registry.search(workspace, "甲乙", "default")
        assert isinstance(result, QueryResult)
        assert [i.text for i in result.context] == ["庚辛壬癸", "甲乙丙丁戊"]
        assert result.context_result.tokens_used == 9
        for item in result.context:
            assert read_evidence(workspace, item.evidence_id, None) == item


def test_reversed_fusion_clips_the_highest_priority_merged_source(
    tmp_path, monkeypatch
):
    source = tmp_path / "input"
    source.mkdir()
    (source / "a.txt").write_text("match")
    (source / "b.txt").write_text("甲乙🙂丁戊己庚辛壬癸")
    config = profile(
        tmp_path,
        rerank=True,
        reranker={"batch_size": 4},
        splitter={"chunk_size": 5, "overlap": 2},
        context={"max_tokens": 7},
    )
    monkeypatch.setattr(
        cross_encoder,
        "load",
        lambda cache: nullcontext(lambda query, batch: [0.0, 1.0, 2.0, 3.0]),
    )
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
        result = registry.search(workspace, "match", "default")
        assert isinstance(result, QueryResult)
        ranked = result.retrieval.candidates
        assert [c.extensions["rerank"]["original_rank"] for c in ranked] == [4, 3, 2, 1]
        (item,) = result.context_result.items
        assert item.title == "b.txt"
        assert item.text == "甲乙🙂丁戊己庚"
        assert item.truncated and result.tokens_used == 7
        assert set(item.chunk_ids) == {c.chunk_id for c in ranked[:3]}
        assert read_evidence(workspace, item.evidence_id, None) == item


def test_rerank_fallback_keeps_fusion_and_marks_degraded(tmp_path, monkeypatch):
    source = tmp_path / "input.txt"
    source.write_text("match")
    config = profile(tmp_path, rerank=True, reranker={"on_error": "fallback"})
    monkeypatch.setattr(
        cross_encoder, "load", lambda cache: nullcontext(lambda query, batch: [])
    )
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
        result = registry.search(workspace, "match", "default")
        assert isinstance(result, QueryResult)
        assert result.status == "degraded" and not result.evaluation_eligible
        assert result.warnings == ("rerank: INVALID_SCORES",)
        assert result.context[0].text == "match"
        assert "rrf" in result.candidates[0].extensions
        assert "rerank" not in result.candidates[0].extensions
