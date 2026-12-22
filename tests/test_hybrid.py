from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from mcp_knowledge_hub.bootstrap import Registry, build_tokenizer, resolve_config
from mcp_knowledge_hub.contracts import ContractError, QueryResult
from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE


def hybrid(root: Path, *, store="memory", strict=True, **retrieval):
    data = yaml.safe_load(DEFAULT_PROFILE)
    data["workspace"] = str(root / "workspace")
    data["providers"]["vector_store"]["isolated"]["provider"] = store
    data["retrieval"] = retrieval
    data["evaluation"] = {"strict_routes": strict}
    profile = root / "config.yaml"
    profile.write_text(yaml.safe_dump(data))
    return resolve_config(profile, environ={})


def test_search_pins_both_indexes_across_republication(tmp_path: Path):
    config = hybrid(tmp_path, store="chroma")
    source = tmp_path / "input"
    source.mkdir()
    path = source / "notes.txt"
    path.write_text("old")
    (source / "guide.txt").write_text("guide")
    with Registry(config) as registry, registry.workspace() as workspace:
        initial = registry.ingest(workspace, source)
        path.write_text("new")
        published = []

        def replace(event):
            if event.stage == "root" and event.kind == "start":
                published.append(registry.ingest(workspace, path))

        result = registry.search(workspace, "old", "default", (replace,))
        assert isinstance(result, QueryResult)
        assert result.snapshot_id == initial.generation
        assert result.context[0].text == "old"
        assert result.candidates[0].route_ranks == {"dense": 1, "bm25": 1}
        assert published[0].status == "published"
    with Registry(config) as registry, registry.workspace() as workspace:
        for text in ("new", "guide"):
            result = registry.search(workspace, text, "default", ())
            assert isinstance(result, QueryResult)
            assert result.snapshot_id == published[0].generation
            assert result.context[0].text == text
            assert result.candidates[0].route_ranks == {"dense": 1, "bm25": 1}


@pytest.mark.parametrize(
    "damage",
    ["dense_write", "dense_count", "sparse_write", "sparse_id", "sparse_fingerprint"],
)
def test_invalid_update_keeps_old_snapshot_searchable(tmp_path, monkeypatch, damage):
    from chromadb import Collection

    config = hybrid(tmp_path, store="chroma")
    path = tmp_path / "notes.txt"
    path.write_text("old")
    with Registry(config) as registry, registry.workspace() as workspace:
        initial = registry.ingest(workspace, path)
        path.write_text("new")
        build = workspace.sparse.build

        def corrupt(collection, generation, chunks, tokenizer, previous):
            if damage == "sparse_write":
                raise OSError
            if damage == "sparse_id":
                chunks = [c.model_copy(update={"id": "a" * 64}) for c in chunks]
            if damage == "sparse_fingerprint":
                tokenizer = replace(tokenizer, revision="other")
            return build(collection, generation, chunks, tokenizer, previous)

        def drop(*args, **kwargs):
            if damage == "dense_write":
                raise OSError

        if damage.startswith("dense"):
            monkeypatch.setattr(Collection, "upsert", drop)
        else:
            monkeypatch.setattr(workspace.sparse, "build", corrupt)
        failed = registry.ingest(workspace, path)
        assert failed.status == "failed"
    with Registry(config) as registry, registry.workspace() as workspace:
        result = registry.search(workspace, "old", "default", ())
        assert isinstance(result, QueryResult)
        assert result.snapshot_id == initial.generation
        assert result.candidates[0].route_ranks == {"dense": 1, "bm25": 1}
        assert result.context[0].text == "old"
        with pytest.raises(KeyError):
            workspace.open_index("default", failed.generation)
        with pytest.raises((KeyError, FileNotFoundError)):
            workspace.sparse.open("default", failed.generation, build_tokenizer(config))


def noisy_corpus(tmp_path: Path) -> Path:
    source = tmp_path / "input"
    source.mkdir()
    (source / "target.txt").write_text("match with a much longer description")
    (source / "noise.txt").write_text("match")
    return source


def routes(top_k=1):
    return [
        dict(provider=name, top_k=top_k, timeout_ms=2000) for name in ("dense", "bm25")
    ]


@pytest.mark.parametrize("store", ["memory", "chroma"])
def test_filters_apply_before_either_route_takes_top_k(tmp_path, store):
    config = hybrid(
        tmp_path, store=store, routes=routes(), allowed_collections=["default"]
    )
    source = noisy_corpus(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        for collection in ("default", "private"):
            assert registry.ingest(workspace, source, collection).status == "published"
        unfiltered = registry.search(workspace, "match", "default", ())
        assert isinstance(unfiltered, QueryResult)
        assert unfiltered.context[0].title == "noise.txt"
        assert unfiltered.candidates[0].route_ranks == {"dense": 1, "bm25": 1}
        filters = {"source_key": "target.txt"}
        result = registry.search(workspace, "match", "default", (), filters=filters)
        assert isinstance(result, QueryResult)
        (item,) = result.context
        assert (item.collection_id, item.title) == ("default", "target.txt")
        assert result.candidates[0].route_ranks == {"dense": 1, "bm25": 1}
        denied = registry.search(workspace, "match", "private", (), filters=filters)
        assert isinstance(denied, ContractError) and denied.code == "ACCESS_DENIED"
        empty = registry.search(
            workspace,
            "match",
            "default",
            (),
            filters={**filters, "document_id": "absent"},
        )
        assert isinstance(empty, QueryResult) and empty.status == "success"
        assert empty.candidates == empty.context == ()


@pytest.mark.parametrize("parallel", [True, False])
def test_hybrid_schedule_and_fusion(tmp_path, monkeypatch, parallel):
    from threading import Barrier

    from chromadb import Collection

    from mcp_knowledge_hub.observability.events import read_trace
    from mcp_knowledge_hub.plugins.embedding import Embedding
    from mcp_knowledge_hub.plugins.tokenization import MixedTokenizer

    settings = {} if parallel else {"execution": "serial"}
    config = hybrid(tmp_path, store="chroma", strict=True, routes=routes(2), **settings)
    source = tmp_path / "input"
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
        gate = Barrier(2, timeout=1)
        calls = []
        embed = Embedding.embed_query
        tokenize = MixedTokenizer.tokenize

        def encode(self, *args, **kwargs):
            calls.append("encode")
            if parallel:
                gate.wait()
            return embed(self, *args, **kwargs)

        def query(self, **kwargs):
            calls.append("dense")
            assert kwargs["n_results"] == 2
            return {"ids": [[ids["A"], ids["B"]]], "distances": [[0.1, 0.6]]}

        def terms(self, text):
            calls.append("bm25")
            if parallel:
                gate.wait()
            return tokenize(self, text)

        monkeypatch.setattr(Embedding, "embed_query", encode)
        monkeypatch.setattr(Collection, "query", query)
        monkeypatch.setattr(MixedTokenizer, "tokenize", terms)
        result = registry.search(workspace, "  match ", "default")
        assert isinstance(result, QueryResult)
        if not parallel:
            assert calls == ["encode", "dense", "bm25"]
        first = result.candidates[0]
        assert first.chunk_id == ids["B"]
        assert first.route_ranks == {"dense": 2, "bm25": 1}
        assert {c.chunk_id for c in result.candidates} == {ids[n] for n in "ABC"}
        trace = read_trace(config.workspace, result.trace_id)
        assert trace.status == "success"
        assert trace.events[0].query_length == len("  match ")
        ends = {e.stage: e for e in trace.events if e.kind == "success"}
        assert (
            ends["dense"].dense
            and ends["dense"].dense.hits[1].chunk_id == first.chunk_id
        )
        assert (
            ends["bm25"].bm25 and ends["bm25"].bm25.hits[0].chunk_id == first.chunk_id
        )
        assert ends["fusion"].fusion
        assert ends["fusion"].fusion[0].contributions == {
            "dense": 1 / 62,
            "bm25": 1 / 61,
        }
        for name in ("dense", "bm25", "fusion"):
            assert ends[name].duration_ms is not None
            assert ends[name].snapshot_id == result.snapshot_id


@pytest.mark.parametrize(
    ("slow", "operation"),
    [("dense", "query"), ("dense", "get_collection"), ("bm25", "retrieve")],
)
@pytest.mark.parametrize("execution", ["parallel", "serial"])
def test_optional_timeout_keeps_filtered_results_and_closes_trace(
    tmp_path, monkeypatch, slow, operation, execution
):
    from threading import Event

    from chromadb import Collection
    from chromadb.api.client import Client

    from mcp_knowledge_hub.infrastructure.sparse import SparseIndex
    from mcp_knowledge_hub.observability.events import read_trace

    policy = routes()
    policy[0 if slow == "dense" else 1]["timeout_ms"] = 100
    config = hybrid(
        tmp_path,
        store="chroma",
        routes=policy,
        execution=execution,
        allowed_collections=["default"],
    )
    source = noisy_corpus(tmp_path)
    release = Event()
    done = Event()
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)

        def blocked(*args, **kwargs):
            release.wait(1)
            done.set()
            raise OSError("private-sentinel")

        backends = {
            "query": Collection,
            "get_collection": Client,
            "retrieve": SparseIndex,
        }
        monkeypatch.setattr(backends[operation], operation, blocked)
        try:
            result = registry.search(
                workspace, "match", "default", filters={"source_key": "target.txt"}
            )
            assert not done.is_set()
        finally:
            release.set()
        assert done.wait(1)
        assert isinstance(result, QueryResult)
        assert result.status == "degraded"
        assert result.failed_routes == {slow: "TIMEOUT"}
        assert not result.evaluation_eligible
        (item,) = result.context
        assert item.title == "target.txt"
        assert result.candidates[0].route_ranks == {
            ("dense" if slow == "bm25" else "bm25"): 1
        }
        trace = read_trace(config.workspace, result.trace_id)
        assert trace.status == trace.events[-1].kind == "degraded"
        assert "private-sentinel" not in trace.model_dump_json()
        assert "target.txt" not in trace.model_dump_json()
        for route in ("dense", "bm25"):
            start, end = [e for e in trace.events if e.stage == route]
            assert start.filter_sources == {
                "collection_id": "request",
                "allowed_collections": "configuration",
                "source_key": "explicit",
            }
            assert end.kind == ("timeout" if route == slow else "success")


@pytest.mark.parametrize("mode", ["optional", "required", "minimum", "both"])
def test_route_failures_cannot_relax_domain_or_success_policy(
    tmp_path, monkeypatch, mode
):
    from mcp_knowledge_hub.infrastructure.sparse import SparseIndex
    from mcp_knowledge_hub.infrastructure.vectors import VectorStore
    from mcp_knowledge_hub.observability.events import read_trace

    policy = routes()
    policy[1]["required"] = mode == "required"
    config = hybrid(
        tmp_path,
        routes=policy,
        min_successful_routes=2 if mode == "minimum" else 1,
        strict=False,
    )
    source = noisy_corpus(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)

        def unsupported(*args, **kwargs):
            raise NotImplementedError("unsupported constraint")

        monkeypatch.setattr(SparseIndex, "retrieve", unsupported)
        if mode == "both":
            monkeypatch.setattr(VectorStore, "search", unsupported)
        result = registry.search(
            workspace, "match", "default", filters={"source_key": "target.txt"}
        )
        trace = read_trace(config.workspace, result.trace_id)
        if mode == "optional":
            assert isinstance(result, QueryResult)
            assert (
                result.status == trace.status == "degraded"
                and result.evaluation_eligible
            )
            assert result.failed_routes == {"bm25": "FILTER_UNSUPPORTED"}
            assert [item.title for item in result.context] == ["target.txt"]
        else:
            assert isinstance(result, ContractError)
            assert trace.status == "failed"
            assert all(e.stage not in ("fusion", "context") for e in trace.events)
        failed = {
            e.stage for e in trace.events if e.kind == "failed" and e.parent_span_id
        }
        assert failed == ({"dense", "bm25"} if mode == "both" else {"bm25"})
