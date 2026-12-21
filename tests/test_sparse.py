import sys
from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import build_tokenizer, resolve_config
from mcp_knowledge_hub.bootstrap.schema import Route


def test_demo_tokenizer_keeps_identifiers_and_splits_cjk_runs():
    config = resolve_config(Path("examples/config/demo.yaml"), environ={})
    route = next(r for r in config.retrieval.routes if r.provider == "bm25")
    tokenizer = build_tokenizer(route)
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
    return build_tokenizer(
        Route(provider="bm25", top_k=5, timeout_ms=1000, tokenizer=name)
    )


@pytest.mark.parametrize("name", ["jieba", "sudachipy"])
def test_missing_plugin_records_fallback_without_reusing_default_fingerprint(
    name: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setitem(sys.modules, name, None)
    tokenizer = tokenizer_for(name)
    assert tokenizer.effective == "cjk_mixed"
    assert tokenizer.requested == name
    assert tokenizer.tokenize("图書館") == ("图書", "書館")
    assert tokenizer.fingerprint != tokenizer_for("cjk_mixed").fingerprint


@pytest.mark.parametrize(
    ("name", "text"), [("jieba", "清华大学"), ("sudachipy", "東京都")]
)
def test_installed_plugin_segments_cjk_and_preserves_code(name: str, text: str):
    pytest.importorskip(name)
    if name == "sudachipy":
        pytest.importorskip("sudachidict_core")
    tokenizer = tokenizer_for(name)
    assert tokenizer.effective == name
    assert tokenizer.tokenize(text + "C++ get_chunk") == (text, "c++", "get_chunk")
    assert tokenizer.fingerprint == tokenizer_for(name).fingerprint
