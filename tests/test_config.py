import hashlib
import json
from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, resolve_config

from .redaction import (
    SENTINEL,
    GuardedEnvironment,
    assert_credential_rotation,
    assert_redacted,
)

SAMPLES = Path(__file__).resolve().parents[1] / "examples" / "config"


def test_demo_resolves_to_local_retrieval_without_credentials():
    result = resolve_config(SAMPLES / "demo.yaml", environ={})
    assert result.profile == "demo"
    assert not result.features.generation
    assert not result.retrieval.reranker.enabled
    assert [route.provider for route in result.retrieval.routes] == ["dense", "bm25"]
    assert result.retrieval.fusion.provider == "rrf"
    assert set(result.components) == {"embedding", "vector_store"}
    assert result.components["embedding"].provider == "local"
    assert result.components["vector_store"].provider == "chroma"


def test_each_profile_selects_only_its_enabled_components():
    local = resolve_config(SAMPLES / "local.yaml", environ={})
    assert local.components["embedding"].model_ref == "bge"
    assert local.components["vector_store"].path == "indexes/chroma"
    assert not local.allow_network
    test = resolve_config(SAMPLES / "test.yaml", environ={})
    assert test.workspace == ":temporary:"
    assert test.ingestion.cache == []
    assert not test.evaluation.evaluators
    assert test.observability.backend == "memory"
    assert not test.allow_network
    assert test.components["embedding"].provider == "fake"
    assert test.components["vector_store"].provider == "memory"
    assert [route.provider for route in test.retrieval.routes] == ["fake"]
    cloud = resolve_config(SAMPLES / "cloud.yaml", environ={"HUB_CHAT_KEY": "fixture"})
    assert cloud.allow_network
    assert set(cloud.components) == {"embedding", "vector_store", "llm"}
    assert cloud.components["llm"].endpoint == "https://chat.example.invalid/v1"


def test_override_order_recurses_into_maps_and_replaces_lists(tmp_path: Path):
    module = tmp_path / "retrieval.yaml"
    module.write_text(
        "retrieval: {context: {top_k: 6, max_tokens: 900}}\n", encoding="utf-8"
    )
    profile = tmp_path / "local.yaml"
    base = SAMPLES / "local.yaml"
    profile.write_text(
        base.read_text(encoding="utf-8") + "retrieval: {context: {top_k: 7}}\n",
        encoding="utf-8",
    )
    env = {"MKH__RETRIEVAL__CONTEXT__TOP_K": "8"}
    cli = {"retrieval": {"context": {"top_k": 9}}, "ingestion": {"cache": ["file"]}}
    results = [
        resolve_config(base, environ={}),
        resolve_config(base, modules=[module], environ={}),
        resolve_config(profile, modules=[module], environ={}),
        resolve_config(profile, modules=[module], environ=env),
        resolve_config(profile, modules=[module], environ=env, cli=cli),
    ]
    assert [r.retrieval.context.top_k for r in results] == [5, 6, 7, 8, 9]
    assert results[-1].retrieval.context.max_tokens == 900
    assert results[-1].ingestion.cache == ["file"]


@pytest.mark.parametrize(
    ("cli", "path"),
    [
        (
            {"ingestion": {"splitter": {"chunk_size": 64, "overlap": 64}}},
            "ingestion.splitter.overlap",
        ),
        (
            {"retrieval": {"min_successful_routes": 3}},
            "retrieval.min_successful_routes",
        ),
        (
            {"providers": {"vector_store": {"chroma_local": {"model_ref": "absent"}}}},
            "providers.vector_store.chroma_local.model_ref",
        ),
        ({"skills": []}, "skills"),
        ({"retrieval": {"context": {"topk": 12}}}, "retrieval.context.topk"),
        ({"features": {"agent": "false"}}, "features.agent"),
        (
            {
                "retrieval": {
                    "routes": [{"provider": "bm25", "top_k": True, "timeout_ms": 500}]
                }
            },
            "retrieval.routes.0.top_k",
        ),
        ({"active": {"embedding": "missing"}}, "active.embedding"),
        ({"active": {"llm": "missing"}}, "active.llm"),
        (
            {"providers": {"embedding": {"local_demo": {"model_ref": "missing"}}}},
            "providers.embedding.local_demo.model_ref",
        ),
        (
            {"models": {"demo_multilingual": {"revision": "latest"}}},
            "models.demo_multilingual.revision",
        ),
        (
            {"models": {"demo_multilingual": {"revision": " latest "}}},
            "models.demo_multilingual.revision",
        ),
        (
            {"models": {"demo_multilingual": {"revision": "  "}}},
            "models.demo_multilingual.revision",
        ),
        (
            {"models": {"demo_multilingual": {"name": "  "}}},
            "models.demo_multilingual.name",
        ),
        ({"features": {"agent": True}}, "features.agent"),
        ({"features": {"generation": True}}, "active.llm"),
        ({"retrieval": {"reranker": {"enabled": True}}}, "active.reranker"),
    ],
)
def test_invalid_configuration_points_to_the_field(cli, path):
    with pytest.raises(ConfigError) as error:
        resolve_config(SAMPLES / "demo.yaml", cli=cli, environ={})
    assert error.value.path == path
    assert path in str(error.value)


@pytest.mark.parametrize(
    ("source", "path"),
    [
        ("retrieval:\n  routes: [{top_k: 8, top_k: 9}]", "retrieval.routes.0.top_k"),
        ("features: {agent: false, agent: true}", "features.agent"),
        ("[SECRET-SENTINEL]", "$"),
        ("features: [SECRET-SENTINEL", "$"),
        ("models: {answer: {revision: 2026-13-01}}", "models.answer.revision"),
    ],
)
def test_invalid_module_reports_path_without_yaml_text(tmp_path: Path, source, path):
    module = tmp_path / "module.yaml"
    module.write_text(source, encoding="utf-8")
    with pytest.raises(ConfigError) as error:
        resolve_config(SAMPLES / "demo.yaml", modules=[module], environ={})
    assert error.value.path == path
    assert_redacted(error.value)


def test_credentials_follow_enabled_components_even_without_generation():
    cloud = SAMPLES / "cloud.yaml"
    with pytest.raises(ConfigError) as missing:
        resolve_config(cloud, environ={})
    assert missing.value.path == "providers.llm.chat.api_key_env"
    assert "HUB_CHAT_KEY" in str(missing.value)
    cli: dict[str, object] = {"features": {"generation": False}}
    assert "llm" not in resolve_config(cloud, environ={}, cli=cli).components
    cli.update(
        {"active": {"reranker": "judge"}, "retrieval": {"reranker": {"enabled": True}}}
    )
    with pytest.raises(ConfigError) as missing:
        resolve_config(cloud, environ={"HUB_JUDGE_KEY": "  "}, cli=cli)
    assert missing.value.path == "providers.reranker.judge.api_key_env"
    selected = resolve_config(cloud, environ={"HUB_JUDGE_KEY": "fixture"}, cli=cli)
    assert set(selected.components) == {"embedding", "vector_store", "reranker"}


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"api_key_env": None}, "api_key_env"),
        ({"api_key_env": "SECRET-SENTINEL"}, "api_key_env"),
        ({"api_key": "SECRET-SENTINEL"}, "api_key"),
        ({"endpoint": "https://chat.invalid/v1?token=SECRET-SENTINEL"}, "endpoint"),
        ({"endpoint": "https://SECRET-SENTINEL@chat.invalid"}, "endpoint"),
        ({"endpoint": None}, "endpoint"),
    ],
)
def test_remote_requires_a_key_reference_and_credential_free_endpoint(patch, field):
    with pytest.raises(ConfigError) as error:
        resolve_config(
            SAMPLES / "cloud.yaml",
            environ={"HUB_CHAT_KEY": SENTINEL},
            cli={"providers": {"llm": {"chat": patch}}},
        )
    assert error.value.path == f"providers.llm.chat.{field}"
    assert_redacted(error.value)


@pytest.mark.parametrize(
    ("profile", "cli", "path"),
    [
        ("test", {"allow_network": True}, "allow_network"),
        ("test", {"workspace": "./data"}, "workspace"),
        (
            "test",
            {"providers": {"embedding": {"fixed": {"provider": "local"}}}},
            "providers.embedding.fixed.provider",
        ),
        (
            "test",
            {"providers": {"vector_store": {"isolated": {"path": "/data"}}}},
            "providers.vector_store.isolated.path",
        ),
        (
            "test",
            {
                "retrieval": {
                    "routes": [{"provider": "dense", "top_k": 2, "timeout_ms": 10}]
                }
            },
            "retrieval.routes.0.provider",
        ),
        ("cloud", {"allow_network": False}, "allow_network"),
        (
            "local",
            {
                "providers": {
                    "embedding": {"bge_local": {"endpoint": "https://remote.invalid"}}
                }
            },
            "providers.embedding.bge_local.endpoint",
        ),
    ],
)
def test_profile_guards_apply_after_overrides(profile, cli, path):
    with pytest.raises(ConfigError) as error:
        resolve_config(SAMPLES / f"{profile}.yaml", cli=cli, environ={})
    assert error.value.path == path


@pytest.mark.parametrize("rerank_only", [False, True])
def test_only_enabled_credentials_are_read_and_rotation_is_safe(rerank_only: bool):
    active, inactive = "HUB_CHAT_KEY", "HUB_JUDGE_KEY"
    cli = {}
    if rerank_only:
        active, inactive = inactive, active
        cli = {
            "features": {"generation": False},
            "active": {"reranker": "judge"},
            "retrieval": {"reranker": {"enabled": True}},
        }

    def resolve(secret: str):
        env = GuardedEnvironment({active: secret}, inactive={inactive})
        return resolve_config(SAMPLES / "cloud.yaml", environ=env, cli=cli)

    assert_credential_rotation(resolve)


def test_safe_export_and_canonical_fingerprint_exclude_process_inputs():
    path = SAMPLES / "cloud.yaml"
    first = resolve_config(
        path,
        environ={"HUB_CHAT_KEY": SENTINEL},
        cli={
            "runtime": {"started_at": "2026-12-20T00:00:00Z", "temp_dir": "/tmp/first"},
            "workspace": "./工作区",
        },
    )
    second = resolve_config(
        path,
        environ={"HUB_CHAT_KEY": SENTINEL},
        cli={
            "workspace": "./工作区",
            "runtime": {
                "temp_dir": "/tmp/second",
                "started_at": "2026-12-20T00:01:00Z",
            },
        },
    )
    exported = first.model_dump(mode="json")
    assert "runtime" not in exported
    assert_redacted(first, first.summary, second, second.summary)
    assert first.summary["components"]["llm"] == {
        "alias": "chat",
        "provider": "openai",
        "model": "chat-model",
        "revision": "fixture-v2",
    }
    assert "reranker" not in first.summary["components"]
    canonical = json.dumps(
        exported, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    assert (
        first.fingerprint
        == second.fingerprint
        == hashlib.sha256(canonical.encode()).hexdigest()
    )
    assert first.summary["fingerprint"] == first.fingerprint


@pytest.mark.parametrize(
    "cli",
    [
        {"models": {"answer": {"revision": "fixture-v3"}}},
        {"ingestion": {"splitter": {"overlap": 32}}},
        {
            "providers": {
                "llm": {"chat": {"endpoint": "https://other.example.invalid/v1"}}
            }
        },
    ],
)
def test_fingerprint_tracks_result_affecting_inputs(cli):
    path = SAMPLES / "cloud.yaml"
    env = {"HUB_CHAT_KEY": "fixture"}
    original = resolve_config(path, environ=env)
    changed = resolve_config(path, environ=env, cli=cli)
    assert changed.fingerprint != original.fingerprint


def test_alias_switch_checks_only_the_selected_credential():
    alternate = {
        "provider": "deepseek",
        "model_ref": "answer",
        "endpoint": "https://chosen.example.invalid/v1",
        "api_key_env": "CHOSEN_KEY",
    }
    result = resolve_config(
        SAMPLES / "cloud.yaml",
        cli={"active": {"llm": "other"}, "providers": {"llm": {"other": alternate}}},
        environ=GuardedEnvironment(
            {"CHOSEN_KEY": SENTINEL}, inactive={"HUB_CHAT_KEY", "HUB_JUDGE_KEY"}
        ),
    )
    assert_redacted(result, result.summary)
    assert result.components["llm"].provider == "deepseek"
    assert result.summary["components"]["llm"]["alias"] == "other"


@pytest.mark.parametrize(
    ("env", "cli", "path"),
    [
        ({"MKH__FEATURES__AGENT": "!!bool SECRET-SENTINEL"}, {}, "features.agent"),
        (
            {"MKH__WORKSPACE": "SECRET-SENTINEL"},
            {"providers": {"llm": {"chat": {"api_key_env": "MKH__WORKSPACE"}}}},
            "providers.llm.chat.api_key_env",
        ),
        (
            {"MKH__MODELS__ANSWER__NAME": SENTINEL},
            {
                "providers": {
                    "llm": {"chat": {"api_key_env": "MKH__MODELS__ANSWER__NAME"}}
                }
            },
            "providers.llm.chat.api_key_env",
        ),
        (
            {"MKH__FEATURES__AGENT": "true", "MKH__features__agent": "false"},
            {},
            "features.agent",
        ),
    ],
)
def test_invalid_environment_input_is_not_exported(env, cli, path):
    with pytest.raises(ConfigError) as error:
        resolve_config(
            SAMPLES / "cloud.yaml", environ={"HUB_CHAT_KEY": SENTINEL, **env}, cli=cli
        )
    assert error.value.path == path
    assert_redacted(error.value)


def test_yaml_cannot_reuse_a_mapping_key_as_a_value():
    with pytest.raises(ConfigError) as error:
        resolve_config(
            SAMPLES / "local.yaml",
            environ={"MKH__MODELS": "{x: {&a name: YYY, revision: *a}}"},
        )
    assert error.value.path == "models.x.revision"


@pytest.mark.parametrize(
    ("cli", "path"),
    [
        (
            {"evaluation": {"evaluators": [{"provider": "ragas", "enabled": True}]}},
            "evaluation.evaluators.0.provider",
        ),
        ({"ingestion": {"cache": ["file"]}}, "ingestion.cache"),
        (
            {
                "features": {"observability": True},
                "observability": {"backend": "sqlite"},
            },
            "observability.backend",
        ),
    ],
)
def test_test_profile_prevents_real_evaluators_and_persistence(cli, path):
    with pytest.raises(ConfigError) as error:
        resolve_config(SAMPLES / "test.yaml", cli=cli, environ={})
    assert error.value.path == path
