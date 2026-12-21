import sys
from importlib.metadata import version
from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, build_tokenizer, resolve_config
from mcp_knowledge_hub.contracts import Chunk, SourceRange
from mcp_knowledge_hub.infrastructure.workspace import open_workspace

PLUGIN_MODULES = {"jieba": ("jieba",), "sudachipy": ("sudachipy", "sudachidict_core")}


def test_demo_tokenizer_keeps_identifiers_and_splits_cjk_runs():
    config = resolve_config(Path("examples/config/demo.yaml"), environ={})
    tokenizer = build_tokenizer(config)
    assert tokenizer.tokenize("知识库Get_Chunk42，C++ Search 東京タワーの本。猫") == (
        "知识",
        "识库",
        "get_chunk42",
        "c++",
        "search",
        "東京",
        "京タ",
        "タワ",
        "ワー",
        "ーの",
        "の本",
        "猫",
    )


def tokenizer_for(name: str):
    route = {
        "provider": "bm25",
        "top_k": 5,
        "timeout_ms": 1000,
        "tokenizer": name,
        "tokenizer_fallback": "cjk_mixed",
    }
    config = resolve_config(
        Path("examples/config/demo.yaml"),
        environ={},
        cli={"retrieval": {"routes": [route]}},
    )
    return build_tokenizer(config)


@pytest.mark.parametrize("name", PLUGIN_MODULES)
def test_missing_plugin_records_fallback_without_reusing_default_fingerprint(
    name: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setitem(sys.modules, name, None)
    tokenizer = tokenizer_for(name)
    assert tokenizer.effective == "cjk_mixed"
    assert tokenizer.requested == name
    assert tokenizer.tokenize("图書館") == ("图書", "書館")
    assert tokenizer.fingerprint != tokenizer_for("cjk_mixed").fingerprint


@pytest.mark.tokenizer_contract
@pytest.mark.parametrize("name", ["cjk_mixed", *PLUGIN_MODULES])
def test_tokenizer_contract(name: str, record_testsuite_property):
    for module in PLUGIN_MODULES.get(name, ()):
        pytest.importorskip(module)
        package = module.replace("_", "-")
        record_testsuite_property("dependency", f"{package} {version(package)}")
    tokenizer = tokenizer_for(name)
    assert tokenizer.requested == tokenizer.effective == name
    tokens = tokenizer.tokenize("清华大学 東京都 C++ Get_Chunk")
    assert tokens[-2:] == ("c++", "get_chunk")
    if name == "cjk_mixed":
        assert tokens[:-2] == ("清华", "华大", "大学", "東京", "京都")
    elif name == "jieba":
        assert "清华大学" in tokens
    else:
        assert "東京都" in tokens
    assert tokenizer.fingerprint == tokenizer_for(name).fingerprint


def chunk(key: str, text: str, title: str = "") -> Chunk:
    return Chunk(
        id=key,
        chunk_set_id="set",
        document_version_id="v1",
        source_ranges=(SourceRange(start=0, end=len(text), block_id=key),),
        original_text=text,
        retrieval_text=title + " " + text,
    )


def test_bm25_uses_term_frequency_and_length_and_returns_ranked_candidates():
    chunks = [
        chunk("long", "hub manual page"),
        chunk("short", "hub"),
        chunk("repeat", "hub hub"),
    ]
    with open_workspace(None, None) as workspace:
        index = workspace.sparse.build("docs", "g1", chunks, tokenizer_for("cjk_mixed"))
        hits = index.retrieve("Hub", limit=2)
        assert [hit.chunk_id for hit in hits] == ["repeat", "short"]
        assert [hit.route_ranks["bm25"] for hit in hits] == [1, 2]
        assert [hit.stage_rank for hit in hits] == [1, 2]
        assert hits[0].scores["bm25"] == pytest.approx(0.18360566)
        assert hits[1].scores["bm25"] == pytest.approx(0.16786804)


@pytest.mark.parametrize("texts", [[], ["..."], ["manual"]])
def test_empty_or_unmatched_retrieval_has_no_candidates(texts: list[str]):
    with open_workspace(None, None) as workspace:
        index = workspace.sparse.build(
            "docs", "g1", [chunk("item", t) for t in texts], tokenizer_for("cjk_mixed")
        )
        assert index.retrieve("absent", limit=1) == ()
        assert index.retrieve("", limit=1) == ()


def test_reopen_searches_enriched_text_by_collection_and_generation(tmp_path: Path):
    tokenizer = tokenizer_for("cjk_mixed")
    chunks = [
        chunk("b", "東京タワー", "知识库"),
        chunk("a", "C++ get_chunk", "知识库"),
        chunk("c", "C get chunk", "Manual"),
    ]
    with open_workspace(tmp_path, tmp_path / "chroma") as workspace:
        workspace.sparse.build("docs", "g1", chunks, tokenizer)
        workspace.sparse.build("docs", "g2", [], tokenizer)
        workspace.sparse.build("other", "g1", [], tokenizer)
    with open_workspace(tmp_path, tmp_path / "chroma") as workspace:
        index = workspace.sparse.open("docs", "g1", tokenizer_for("cjk_mixed"))
        for query, ids in [
            ("知识库", ["a", "b"]),
            ("東京", ["b"]),
            ("C++", ["a"]),
            ("get_chunk", ["a"]),
            ("manual", ["c"]),
        ]:
            assert [hit.chunk_id for hit in index.retrieve(query, limit=3)] == ids


def test_reopening_with_another_tokenizer_requires_rebuild_even_on_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setitem(sys.modules, "jieba", None)
    with open_workspace(tmp_path, tmp_path / "chroma") as workspace:
        workspace.sparse.build(
            "docs", "g1", [chunk("a", "检索")], tokenizer_for("jieba")
        )
    with open_workspace(tmp_path, tmp_path / "chroma") as workspace:
        with pytest.raises(ValueError, match="tokenizer.*rebuild"):
            workspace.sparse.open("docs", "g1", tokenizer_for("cjk_mixed"))
        index = workspace.sparse.open("docs", "g1", tokenizer_for("jieba"))
        assert index.fingerprint == tokenizer_for("jieba").fingerprint
        assert index.retrieve("检索", limit=1)[0].chunk_id == "a"


class DictionaryTokenizer:
    fingerprint = "dictionary-v1"

    def tokenize(self, text: str) -> tuple[str, ...]:
        return tuple(text.split())


def test_changed_plugin_dictionary_rejects_both_open_and_bound_index():
    tokenizer = DictionaryTokenizer()
    with open_workspace(None, None) as workspace:
        index = workspace.sparse.build("docs", "g1", [chunk("a", "search")], tokenizer)
        tokenizer.fingerprint = "dictionary-v2"
        with pytest.raises(ValueError, match="tokenizer.*rebuild"):
            workspace.sparse.open("docs", "g1", tokenizer)
        with pytest.raises(ValueError, match="tokenizer.*rebuild"):
            index.retrieve("search", limit=3)


def test_dictionary_change_during_build_leaves_generation_available_for_retry():
    tokenizer = DictionaryTokenizer()

    def changing_chunks():
        yield chunk("a", "old")
        tokenizer.fingerprint = "dictionary-v2"
        yield chunk("b", "new")

    with open_workspace(None, None) as workspace:
        with pytest.raises(ValueError, match="tokenizer.*rebuild"):
            workspace.sparse.build("docs", "g1", changing_chunks(), tokenizer)
        index = workspace.sparse.build("docs", "g1", [chunk("a", "new")], tokenizer)
        assert index.retrieve("new", limit=1)[0].chunk_id == "a"


def test_optional_tokenizer_requires_explicit_fallback(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(sys.modules, "jieba", None)
    config = resolve_config(
        Path("examples/config/demo.yaml"),
        environ={},
        cli={
            "retrieval": {
                "routes": [
                    {"provider": "dense", "top_k": 3, "timeout_ms": 500},
                    {
                        "provider": "bm25",
                        "tokenizer": "jieba",
                        "top_k": 3,
                        "timeout_ms": 500,
                    },
                ]
            }
        },
    )
    with pytest.raises(ConfigError) as error:
        build_tokenizer(config)
    assert error.value.path == "retrieval.routes.1.tokenizer"
