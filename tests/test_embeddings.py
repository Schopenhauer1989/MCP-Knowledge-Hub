import io
import json
import math
import subprocess
import sys
import urllib.request
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, Registry, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext
from mcp_knowledge_hub.interfaces.cli import main

from .redaction import assert_redacted

pytestmark = pytest.mark.ac04


def test_prepare_model_previews_pinned_download_without_writes(tmp_path: Path):
    cache = tmp_path / "cache"
    preview = subprocess.check_output(
        ["knowledge-hub", "prepare-model", "--cache-dir", cache], text=True
    )
    plan = json.loads(preview)
    assert plan["model"] == "Xenova/bge-small-zh-v1.5"
    assert plan["revision"] == "75c43b069aac4d136ba6bc1122f995fedcfd2781"
    assert plan["bytes"] == 95_291_002
    assert Path(plan["cache"]) == cache / plan["model"] / plan["revision"]
    assert plan["required"] == ["tokenizer.json", "onnx/model.onnx"]
    assert not cache.exists()


def test_check_model_cache_fails_without_downloading(tmp_path: Path):
    cache = tmp_path / "missing"
    result = subprocess.run(
        ["knowledge-hub", "prepare-model", "--cache-dir", cache, "--check"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["required"] == [
        "tokenizer.json",
        "onnx/model.onnx",
    ]
    assert not cache.exists()


def test_prepare_cross_encoder_checks_its_own_cache_and_protects_corrupt_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    args = [
        "knowledge-hub",
        "prepare-model",
        "--model",
        "cross-encoder",
        "--cache-dir",
        str(tmp_path),
    ]
    monkeypatch.setattr(sys, "argv", args + ["--check"])
    assert main() == 1
    plan = json.loads(capsys.readouterr().out)
    assert plan["model"] == "cross-encoder/ms-marco-MiniLM-L6-v2"
    assert plan["bytes"] == 91_722_626
    assert plan["required"] == ["tokenizer.json", "onnx/model.onnx"]
    cache = tmp_path / plan["model"] / plan["revision"]
    assert Path(plan["cache"]) == cache and not cache.exists()
    cache.mkdir(parents=True)
    target = cache / "tokenizer.json"
    target.write_bytes(b"existing")

    def truncated(url, **kwargs):
        assert (
            url
            == f"https://huggingface.co/{plan['model']}/resolve/{plan['revision']}/tokenizer.json"
        )
        return io.BytesIO(b"bad")

    monkeypatch.setattr(urllib.request, "urlopen", truncated)
    monkeypatch.setattr(sys, "argv", args + ["--download"])
    assert main() == 1
    assert "--model cross-encoder --download" in capsys.readouterr().out
    assert target.read_bytes() == b"existing"
    assert list(cache.iterdir()) == [target]


def test_corrupt_download_never_replaces_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setattr(
        sys,
        "argv",
        ["knowledge-hub", "prepare-model", "--cache-dir", str(tmp_path), "--download"],
    )
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(b"truncated")
    )
    assert main() == 1
    plan, error = map(json.loads, capsys.readouterr().out.splitlines())
    assert error["code"] == "MODEL_UNAVAILABLE"
    assert "tokenizer.json" in error["safe_message"]
    assert "prepare-model --download" in error["safe_message"]
    assert not any(p.is_file() for p in Path(plan["cache"]).rglob("*"))


PROFILES = Path(__file__).resolve().parents[1] / "examples/config"
CTX = ExecutionContext(trace_id="ac04")


def test_embedding_contract(embedding_profile: Path):
    profile = embedding_profile.stem
    config = resolve_config(embedding_profile, environ={})
    texts = [
        "超时重试三次",
        "guide",
        "检查网络",
        "guide",
        "更新配置",
        "东京",
        "日志",
        "中文",
        "结束",
    ]
    with Registry(config) as registry:
        encoder = registry.embedding()
        dimension, batch_size = {"test": (32, 4), "local": (512, 8)}[profile]
        assert encoder.batch_size == batch_size
        assert encoder.space.dimension == dimension
        assert encoder.space.normalization == "l2"
        docs = encoder.embed_documents(texts, CTX)
        assert not isinstance(docs, ContractError)
        assert len(docs) == len(texts)
        assert encoder.embed_documents([], CTX) == ()
        assert len({doc.values for doc in docs}) == len(set(texts))
        for text, doc in zip(texts, docs, strict=True):
            query = encoder.embed_query(text, CTX)
            assert not isinstance(query, ContractError)
            assert doc.space == query.space == encoder.space
            assert len(doc.values) == len(query.values) == doc.space.dimension
            assert math.hypot(*doc.values) == pytest.approx(1)
            assert math.dist(doc.values, query.values) < 1e-5
        print(profile, encoder.space, encoder.batch_size, len(docs))
    if profile == "test":
        with Registry(config) as other:
            assert other.embedding().embed_documents(texts, CTX) == docs


def test_input_limit_includes_special_tokens_even_in_last_batch(
    embedding_profile: Path,
):
    profile = embedding_profile.stem
    config = resolve_config(embedding_profile, environ={})
    with Registry(config) as registry:
        encoder = registry.embedding()
        limit = 512
        assert encoder.max_input_tokens == limit
        boundary = "中" * (limit - (2 if profile == "local" else 0))
        accepted = encoder.embed_query(boundary, CTX)
        assert not isinstance(accepted, ContractError)
        excessive = boundary + "私"
        for stage, result in [
            (
                "embed_documents",
                encoder.embed_documents(["ok"] * encoder.batch_size + [excessive], CTX),
            ),
            ("embed_query", encoder.embed_query(excessive, CTX)),
        ]:
            assert isinstance(result, ContractError)
            assert (result.code, result.stage, result.trace_id) == (
                "INPUT_TOO_LONG",
                stage,
                "ac04",
            )
            assert str(limit) in result.safe_message
            assert_redacted(result, sentinels=("私",))


def local_config(cache: Path):
    return resolve_config(
        PROFILES / "local.yaml",
        environ={},
        cli={"providers": {"embedding": {"bge_local": {"path": str(cache)}}}},
    )


def test_local_missing_cache_never_falls_back(tmp_path: Path):
    config = local_config(tmp_path)
    with Registry(config) as registry:
        result = registry.embedding().embed_query("私密", CTX)
        assert isinstance(result, ContractError)
        assert result.code == "MODEL_UNAVAILABLE"
        assert result.stage == "embed_query"
        assert "tokenizer.json" in result.safe_message
        assert "onnx/model.onnx" in result.safe_message
        assert "prepare-model --download" in result.safe_message
        assert "--cache-dir" in result.safe_message
        assert_redacted(result, sentinels=("私密", str(tmp_path)))
        assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("field", ["name", "revision"])
def test_refuses_unpinned_model_before_encoding(field: str):
    config = resolve_config(
        PROFILES / "local.yaml",
        environ={},
        cli={"models": {"bge": {field: "placeholder"}}},
    )
    with Registry(config) as registry, pytest.raises(ConfigError) as error:
        registry.embedding()
    assert error.value.path == f"models.bge.{field}"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"dimension": 31}, "DIMENSION_MISMATCH"),
        ({"revision": "other"}, "SPACE_MISMATCH"),
        ({"preprocessing": "lowercase"}, "SPACE_MISMATCH"),
    ],
)
def test_cannot_mix_index_and_encoder_spaces(change: dict, code: str):
    config = resolve_config(PROFILES / "test.yaml", environ={})
    with Registry(config) as registry:
        encoder = registry.embedding()
        index = encoder.space.model_copy(update=change)
        assert index.id != encoder.space.id
        for result in [
            encoder.embed_query("q", CTX, expected_space=index),
            encoder.embed_documents(["doc"], CTX, expected_space=index),
        ]:
            assert isinstance(result, ContractError)
            assert result.code == code
        assert not isinstance(
            encoder.embed_query("q", CTX, expected_space=encoder.space), ContractError
        )


@pytest.mark.parametrize(
    ("shape", "value", "code"),
    [
        ((2, 1, 511), 1.0, "DIMENSION_MISMATCH"),
        ((1, 1, 512), 1.0, "INVALID_OUTPUT"),
        ((2, 1, 512), 0.0, "INVALID_OUTPUT"),
    ],
)
def test_rejects_invalid_onnx_output(
    tmp_path: Path, shape: tuple[int, ...], value: float, code: str
):
    import numpy as np
    from onnxruntime import InferenceSession
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel

    from mcp_knowledge_hub.plugins.embedding import bge_encoder

    tokenizer = Tokenizer(WordLevel({"甲": 0, "乙": 1}))
    session = Mock(spec=InferenceSession)
    session.run.return_value = [np.full(shape, value, dtype=np.float32)]
    with Registry(local_config(tmp_path)) as registry:
        encoder = replace(
            registry.embedding(),
            load=lambda: nullcontext(bge_encoder(tokenizer, session)),
        )
        result = encoder.embed_documents(["甲", "乙"], CTX)
        assert isinstance(result, ContractError)
        assert (result.stage, result.code) == ("embed_documents", code)


def test_cancellation_before_embedding_never_loads_missing_model(tmp_path: Path):
    config = local_config(tmp_path)
    ctx = ExecutionContext(trace_id="cancel")
    ctx.cancellation.set()
    with Registry(config) as registry:
        result = registry.embedding().embed_query("q", ctx)
        assert isinstance(result, ContractError)
        assert (result.code, result.trace_id) == ("CANCELLED", "cancel")


def test_document_batch_does_not_split_a_string_into_characters():
    config = resolve_config(PROFILES / "test.yaml", environ={})
    with Registry(config) as registry:
        result = registry.embedding().embed_documents("私密", CTX)
        assert isinstance(result, ContractError)
        assert result.code == "INVALID_INPUT"
        assert_redacted(result, sentinels=("私密",))


@pytest.mark.parametrize("values", [(1.0,), (0.0,) * 32])
def test_query_vector_cannot_be_restored_with_incompatible_values(
    values: tuple[float, ...],
):
    config = resolve_config(PROFILES / "test.yaml", environ={})
    with Registry(config) as registry:
        query = registry.embedding().embed_query("q", CTX)
        assert not isinstance(query, ContractError)
        with pytest.raises(ValueError):
            type(query).model_validate({**query.model_dump(), "values": values})


def test_download_requires_full_flag(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(
        sys,
        "argv",
        ["knowledge-hub", "prepare-model", "--cache-dir", str(tmp_path), "--d"],
    )
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *a, **kw: pytest.fail("unexpected network")
    )
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2


def test_invalid_cache_home_reports_option_and_config_field(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    root = "~nonexistent-user-mkh/private"
    monkeypatch.setattr(
        sys, "argv", ["knowledge-hub", "prepare-model", "--cache-dir", root]
    )
    assert main() == 2
    result = json.loads(capsys.readouterr().out)
    assert result["path"] == "--cache-dir"
    config = local_config(Path(root))
    with Registry(config) as registry, pytest.raises(ConfigError) as error:
        registry.embedding()
    assert error.value.path == "providers.embedding.bge_local.path"
    assert_redacted(result, error.value, sentinels=(root,))
