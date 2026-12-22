import logging
import os
from collections.abc import Mapping, Sequence
from ipaddress import ip_address
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from ..core.fusion import ReciprocalRankFusion
from ..core.splitting import Splitter, TokenCounter
from .registry import Registry as Registry
from .schema import Config, LLMComponent
from .sources import ENV_PREFIX, load_layers
from .sources import ConfigError as ConfigError

if TYPE_CHECKING:
    import httpx

    from ..contracts.generation import BaseLLM
    from ..plugins.tokenization import MixedTokenizer


def resolve_config(
    profile: Path,
    *,
    modules: Sequence[Path] = (),
    environ: Mapping[str, str] | None = None,
    cli: Mapping[str, Any] | None = None,
) -> Config:
    env = os.environ if environ is None else environ
    data = load_layers((*modules, profile), env, cli or {})
    try:
        config = Config.model_validate(data)
    except ValidationError as exc:
        raise ConfigError.from_validation(exc) from None
    _check_constraints(config)
    _validate_references(config)
    if config.profile == "test":
        _check_test_profile(config)
    _check_components(config, env)
    return config


def _check_constraints(config: Config) -> None:
    splitter = config.ingestion.splitter
    if splitter.overlap >= splitter.chunk_size:
        raise ConfigError(
            "ingestion.splitter.overlap", "must be smaller than chunk_size"
        )
    if config.retrieval.min_successful_routes > len(config.retrieval.routes):
        raise ConfigError("retrieval.min_successful_routes", "exceeds route count")
    if config.features.agent and not config.features.generation:
        raise ConfigError(
            "features.agent", "enable features.generation or disable agent"
        )


def _validate_references(config: Config) -> None:
    for category, alias in config.active.model_dump().items():
        instances = getattr(config.providers, category)
        if alias is not None and alias not in instances:
            raise ConfigError(f"active.{category}", "unknown instance")
        for name, component in instances.items():
            if component.api_key_env and component.api_key_env.startswith(ENV_PREFIX):
                raise ConfigError(
                    f"providers.{category}.{name}.api_key_env",
                    "reserved override prefix",
                )
            if category == "vector_store" and component.model_ref is None:
                continue
            if component.model_ref not in config.models:
                raise ConfigError(
                    f"providers.{category}.{name}.model_ref", "unknown model"
                )
    for alias, instance in config.providers.llm.items():
        if (instance.provider == "azure_openai") != bool(instance.deployment):
            raise ConfigError(
                f"providers.llm.{alias}.deployment",
                "set deployment only for Azure OpenAI",
            )
    for name, model in config.models.items():
        if model.revision.lower() == "latest":
            raise ConfigError(f"models.{name}.revision", "pin a model revision")


def _check_test_profile(config: Config) -> None:
    if config.allow_network:
        raise ConfigError("allow_network", "test requires offline operation")
    if config.workspace != ":temporary:":
        raise ConfigError("workspace", "test requires temporary storage")
    if config.ingestion.cache:
        raise ConfigError("ingestion.cache", "test requires caches disabled")
    if config.features.observability and config.observability.backend != "memory":
        raise ConfigError("observability.backend", "test requires in-memory traces")
    for i, route in enumerate(config.retrieval.routes):
        if route.provider != "fake":
            raise ConfigError(
                f"retrieval.routes.{i}.provider", "test requires fake routes"
            )
    for i, evaluator in enumerate(config.evaluation.evaluators):
        if evaluator.enabled and evaluator.provider != "fake":
            raise ConfigError(
                f"evaluation.evaluators.{i}.provider", "test requires fake evaluators"
            )


def _loopback(endpoint: str | None) -> bool:
    if not endpoint:
        return False
    url = urlsplit(endpoint)
    try:
        return url.port != 0 and (
            url.hostname == "localhost" or ip_address(url.hostname or "").is_loopback
        )
    except ValueError:
        return False


def _check_components(config: Config, env: Mapping[str, str]) -> None:
    for category, component in config.components.items():
        path = f"providers.{category}.{getattr(config.active, category)}"
        if config.profile == "test":
            expected = "memory" if category == "vector_store" else "fake"
            if component.provider != expected:
                raise ConfigError(f"{path}.provider", f"test requires {expected}")
            if component.path:
                raise ConfigError(f"{path}.path", "test forbids persistent storage")
        if isinstance(component, LLMComponent):
            supported = component.capabilities.model_dump(exclude_defaults=True)
            if component.provider == "fake" and supported:
                raise ConfigError(
                    f"{path}.capabilities", "fake only supports plain text"
                )
            for reason in component.check_capabilities(path, supported):
                logging.getLogger(__name__).warning(reason)
        key = component.api_key_env
        if component.remote:
            if not config.allow_network:
                raise ConfigError("allow_network", f"network disabled for {path}")
            if not component.endpoint:
                raise ConfigError(f"{path}.endpoint", "select a remote endpoint")
            if not key:
                raise ConfigError(
                    f"{path}.api_key_env", "credential reference required"
                )
        elif category == "llm" and component.provider == "ollama":
            if not _loopback(component.endpoint):
                raise ConfigError(
                    f"{path}.endpoint", "select an Ollama loopback endpoint"
                )
            if key:
                raise ConfigError(
                    f"{path}.api_key_env", "local Ollama requires no credential"
                )
        elif component.endpoint:
            raise ConfigError(
                f"{path}.endpoint", "local component cannot use a remote endpoint"
            )
        if key:
            _credential(env, key, path)


def _credential(env: Mapping[str, str], key: str, path: str) -> str:
    value = env.get(key, "").strip()
    if not value:
        raise ConfigError(f"{path}.api_key_env", f"missing credential in {key}")
    return value


def build_splitter(config: Config, counter: TokenCounter) -> Splitter:
    settings = config.ingestion.splitter
    return Splitter(
        settings.provider,
        settings.chunk_size,
        settings.overlap,
        config.ingestion.transform,
        counter,
    )


def build_tokenizer(config: Config) -> "MixedTokenizer":
    from ..plugins.tokenization import TokenizerUnavailable, load_tokenizer

    routes = [
        (i, r) for i, r in enumerate(config.retrieval.routes) if r.provider == "bm25"
    ]
    if len(routes) != 1:
        raise ConfigError("retrieval.routes", "expected one BM25 route")
    index, route = routes[0]
    try:
        return load_tokenizer(
            route.tokenizer or "cjk_mixed", fallback=route.tokenizer_fallback
        )
    except TokenizerUnavailable as exc:
        raise ConfigError(f"retrieval.routes.{index}.tokenizer", str(exc)) from None


def build_fusion(config: Config) -> ReciprocalRankFusion:
    settings = config.retrieval.fusion
    return ReciprocalRankFusion(settings.rank_constant, settings.top_k)


def build_llm(
    config: Config,
    *,
    environ: Mapping[str, str] | None = None,
    transport: "httpx.AsyncBaseTransport | None" = None,
) -> "BaseLLM":
    from ..plugins.chat import ChatCompletions, FixedReply

    alias = config.active.llm
    if not config.features.generation or not alias:
        raise ConfigError(
            "features.generation", "enable generation and select an instance"
        )
    component = config.providers.llm[alias]
    path = f"providers.llm.{alias}"
    env = os.environ if environ is None else environ
    skippable = frozenset(
        name
        for name, policy in component.optional_capabilities.items()
        if policy == "skip"
    )
    if component.provider == "fake" and config.profile == "test":
        return FixedReply(alias, component.capabilities, skippable)
    if component.provider not in {"openai", "azure_openai", "deepseek", "ollama"}:
        raise ConfigError(f"{path}.provider", "unknown generation provider")
    assert component.model_ref and component.endpoint
    model = config.models[component.model_ref].name
    headers = {}
    if component.provider != "ollama":
        assert component.api_key_env
        key = _credential(env, component.api_key_env, path)
        if component.provider == "azure_openai":
            assert component.deployment
            model = component.deployment
            headers = {"api-key": key}
        else:
            headers = {"Authorization": f"Bearer {key}"}
    return ChatCompletions(
        capabilities=component.capabilities,
        alias=alias,
        endpoint=component.endpoint,
        model=model,
        headers=headers,
        transport=transport,
        skippable=skippable,
        token_field="max_tokens"
        if component.provider in {"deepseek", "ollama"}
        else "max_completion_tokens",
    )
