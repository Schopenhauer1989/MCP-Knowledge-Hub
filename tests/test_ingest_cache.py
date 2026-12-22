from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import QueryResult
from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE


def search(registry: Registry, workspace, text: str):
    result = registry.search(workspace, text, "default")
    assert isinstance(result, QueryResult)
    return result


def profile(root: Path):
    data = yaml.safe_load(DEFAULT_PROFILE)
    data.pop("retrieval")
    data["providers"]["vector_store"]["isolated"]["provider"] = "chroma"
    data["workspace"] = str(root / "workspace")
    path = root / "config.yaml"
    path.write_text(yaml.safe_dump(data))
    return resolve_config(path, environ={})


def test_reopened_ingest_skips_unchanged_input_after_query_changes(tmp_path: Path):
    config = profile(tmp_path)
    source = tmp_path / "example.txt"
    source.write_text("public sample")
    with Registry(config) as registry, registry.workspace() as workspace:
        first = registry.ingest(workspace, source)
        assert first.status == "published" and first.encoded == 1
    config.retrieval.fusion.rank_constant = 17
    config.retrieval.routes[0].top_k = 2
    config.retrieval.reranker.top_k = 1
    events = []
    with Registry(config) as registry, registry.workspace() as workspace:
        repeat = registry.ingest(workspace, source, subscribers=(events.append,))
        assert repeat.status == "published"
        assert repeat.skipped == 1
        assert repeat.loaded == repeat.split == repeat.encoded == repeat.written == 0
        assert repeat.generation == first.generation
        terminal = [event for event in events if event.ingest][-1]
        assert terminal.kind == "skipped" and terminal.ingest.reason == "unchanged"
        result = search(registry, workspace, "sample")
        assert result.context[0].document_version_id == terminal.ingest.version_id


def test_identical_text_keeps_both_citations_and_reuses_only_matching_chunks(
    tmp_path: Path,
):

    config = profile(tmp_path)
    source = tmp_path / "docs"
    source.mkdir()
    first = source / "a.md"
    second = source / "b.md"
    first.write_text("# shared\n# original\n")
    second.write_text("\n# shared\n")
    with Registry(config) as registry, registry.workspace() as workspace:
        events = []
        initial = registry.ingest(workspace, source, subscribers=(events.append,))
        assert initial.status == "published"
        assert initial.encoded == 2 and initial.cache_hits == 1 and initial.written == 3
        assert sorted(
            e.ingest.cache_hits for e in events if e.ingest and e.kind == "published"
        ) == [0, 1]
        results = search(registry, workspace, "shared")
        shared = [item for item in results.context if item.text == "# shared\n"]
        assert len({item.document_version_id for item in shared}) == 2
        assert {item.source_ranges[0].start for item in shared} == {0, 1}
        assert len({item.evidence_id for item in shared}) == 2
        for item in shared:
            assert read_evidence(workspace, item.evidence_id, None) == item
    first.write_text("# shared\n# replacement\n")
    with Registry(config) as registry, registry.workspace() as workspace:
        update = registry.ingest(workspace, source)
        assert update.status == "published" and update.skipped == 1
        assert update.encoded == update.cache_hits == 1
        current = search(registry, workspace, "original")
        assert all("bm25" not in hit.route_ranks for hit in current.candidates)
        assert len(current.context) == 3
        assert all("original" not in item.text for item in current.context)
        (retained,) = [item for item in current.context if item in shared]
        assert retained.source_ranges[0].start == 1
        assert read_evidence(workspace, retained.evidence_id, None) == retained


def test_parser_splitter_and_title_changes_preserve_only_compatible_text(
    tmp_path: Path, monkeypatch
):
    import unicodedata

    config = profile(tmp_path)
    source = tmp_path / "sample.md"
    source.write_text("# Atlas\n## Hours\nMonday\n")
    with Registry(config) as registry, registry.workspace() as workspace:
        initial = registry.ingest(workspace, source)
        assert initial.encoded == initial.tokenized == 2
        original = search(registry, workspace, "Atlas")
        assert sum("bm25" in c.route_ranks for c in original.candidates) == 2
        monkeypatch.setattr(unicodedata, "unidata_version", "updated-normalizer")
        parsed = registry.ingest(workspace, source)
        assert parsed.loaded == 1 and parsed.split == parsed.cache_hits == 2
        assert parsed.encoded == parsed.tokenized == 0
        parsed_result = search(registry, workspace, "Atlas")
        assert (
            parsed_result.context[0].document_version_id
            != original.context[0].document_version_id
        )

    config.ingestion.splitter.provider = "recursive"
    with Registry(config) as registry, registry.workspace() as workspace:
        split = registry.ingest(workspace, source)
        assert split.loaded == 0 and split.split == split.cache_hits == 2
        assert split.encoded == split.tokenized == 0
        latest = search(registry, workspace, "Atlas")
        assert {c.chunk_id for c in latest.candidates}.isdisjoint(
            c.chunk_id for c in parsed_result.candidates
        )

    config.ingestion.transform = "none"
    with Registry(config) as registry, registry.workspace() as workspace:
        changed = registry.ingest(workspace, source)
        assert changed.encoded == changed.tokenized == changed.cache_hits == 1
        after = search(registry, workspace, "Atlas")
        assert sum("bm25" in c.route_ranks for c in after.candidates) == 1
        (body,) = [item for item in after.context if "Monday" in item.text]
        assert body.text == "## Hours\nMonday\n"
        assert read_evidence(workspace, body.evidence_id, None) == body


@pytest.mark.parametrize(
    "change",
    [
        {"provider": "other"},
        {"model": "other"},
        {"revision": "fixture-v2"},
        {"preprocessing": "other"},
    ],
)
def test_new_space_reencodes_selected_and_retained_documents_without_retokenizing(
    tmp_path: Path, change
):
    class OtherSpace(Registry):
        def embedding(self):
            encoder = super().embedding()
            return replace(encoder, space=encoder.space.model_copy(update=change))

    config = profile(tmp_path)
    source = tmp_path / "docs"
    source.mkdir()
    selected = source / "keep.txt"
    selected.write_text("manual")
    (source / "other.txt").write_text("retained")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, source).encoded == 2
        old = search(registry, workspace, "retained")

    with OtherSpace(config) as registry, registry.workspace() as workspace:
        update = registry.ingest(workspace, selected)
        assert update.status == "published"
        assert (
            update.loaded == update.split == update.tokenized == update.cache_hits == 0
        )
        assert update.encoded == update.written == 2
        after = search(registry, workspace, "retained")
        assert after.context == old.context
        assert after.candidates[0].route_ranks == {"bm25": 1, "dense": 1}

    with Registry(config) as registry, registry.workspace() as workspace:
        restored = registry.ingest(workspace, selected)
        assert restored.encoded == 2 and restored.cache_hits == 0


def test_unknown_revision_shares_computation_only_inside_one_run(tmp_path: Path):
    class Unpinned(Registry):
        def embedding(self):
            encoder = super().embedding()
            return replace(
                encoder, space=encoder.space.model_copy(update={"revision": "unknown"})
            )

    config = profile(tmp_path)
    source = tmp_path / "docs"
    source.mkdir()
    (source / "one.txt").write_text("shared")
    (source / "two.md").write_text("shared")

    def concurrent_imports():
        with Unpinned(config) as registry, registry.workspace() as workspace:
            nested = []

            def start(event):
                nonlocal started
                if not started and event.stage == "batch" and event.kind == "start":
                    started = True
                    nested.append(service.run(source, "second"))

            started = False
            service = registry.ingestion(workspace, (start,))
            report = service.run(source, "default")
            assert len(nested) == 1 and nested[0].encoded == 1
            assert report.status == "published" and report.written == 2
            assert report.encoded == report.cache_hits == 1

    for _ in range(2):
        concurrent_imports()


def test_tokenizer_change_keeps_dense_and_publishes_new_sparse_results(tmp_path: Path):
    config = profile(tmp_path)
    source = tmp_path / "example.txt"
    source.write_text("shared 清华大学")
    with Registry(config) as registry, registry.workspace() as workspace:
        initial = registry.ingest(workspace, source)
        assert initial.status == "published"
        old = search(registry, workspace, "shared")
    route = config.retrieval.routes[1]
    route.tokenizer = "jieba"
    route.tokenizer_fallback = "cjk_mixed"
    with Registry(config) as registry, registry.workspace() as workspace:
        changed = registry.ingest(workspace, source)
        assert changed.status == "published" and changed.tokenized == 1
        assert (
            changed.loaded
            == changed.split
            == changed.encoded
            == changed.cache_hits
            == 0
        )
        assert changed.written == changed.copied == 0
    with Registry(config) as registry, registry.workspace() as workspace:
        current = search(registry, workspace, "shared")
        assert current.snapshot_id == changed.generation != initial.generation
        assert current.context == old.context
        assert current.candidates[0].route_ranks == {"bm25": 1, "dense": 1}
        assert registry.ingest(workspace, source).skipped == 1


def test_rebuild_resplits_retained_versions_for_new_encoder_budget(
    tmp_path, local_model
):
    import json

    import httpx

    from .test_remote_retrieval import ENV, remote

    def respond(request):
        texts = json.loads(request.content)["input"]
        return httpx.Response(
            200,
            json={
                "model": "vector-model",
                "data": [{"index": i, "embedding": [1, 2]} for i in range(len(texts))],
            },
        )

    config = resolve_config(
        local_model, environ={}, cli={"workspace": str(tmp_path / "data")}
    )
    selected, retained = tmp_path / "left", tmp_path / "right"
    with Registry(config) as original, original.workspace() as workspace:
        for root in (selected, retained):
            root.mkdir()
            (root / "doc.txt").write_text("hello " * 120)
            assert original.ingest(workspace, root).written == 1
        before = search(original, workspace, "hello")
        (retained / "doc.txt").unlink()
        with Registry(
            remote(workspace=str(tmp_path / "data")),
            environ=ENV,
            embedding_transport=httpx.MockTransport(respond),
        ) as updated:
            report = updated.ingest(workspace, selected)
            assert report.status == "published" and report.written == 4
            after = search(updated, workspace, "hello")
            assert {item.document_version_id for item in after.context} == {
                item.document_version_id for item in before.context
            }
            assert len(after.candidates) == 4
            for hit in after.candidates:
                assert hit.route_ranks.keys() == {"dense", "bm25"}
            for item in after.context:
                assert read_evidence(workspace, item.evidence_id, None) == item
