import hashlib
import json
from collections.abc import Collection
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    NonNegativeInt,
    PositiveInt,
    field_validator,
)

from ..contracts.generation import Capabilities
from ..observability.redaction import identifier
from .sources import ConfigError


class Settings(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_min_length=1, allow_inf_nan=False
    )


class Features(Settings):
    generation: bool = False
    agent: bool = False
    mcp: bool = True
    observability: bool = True


class Active(Settings):
    embedding: str
    vector_store: str
    llm: str | None = None
    reranker: str | None = None


class Model(Settings):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str
    revision: str


class Component(Settings):
    provider: str
    model_ref: str | None = None
    path: str | None = None
    endpoint: str | None = None
    api_key_env: str | None = Field(default=None, pattern=r"^[A-Z_][A-Z0-9_]*$")

    @field_validator("endpoint")
    @classmethod
    def check_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        url = urlsplit(value)
        if (
            url.scheme not in {"https", "http"}
            or not url.hostname
            or url.port == 0
            or url.netloc.endswith(":")
            or url.username is not None
            or url.query
            or url.fragment
        ):
            raise ValueError("expected a credential-free endpoint")
        return value

    @property
    def remote(self) -> bool:
        return self.provider in {"openai", "azure_openai", "deepseek", "remote", "llm"}


class EmbeddingComponent(Component):
    dimension: PositiveInt | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class CapabilityPolicy[Name: str](Settings):
    required_capabilities: list[Name] = []
    optional_capabilities: dict[Name, Literal["skip", "fail"]] = {}

    def check_capabilities(self, path: str, supported: Collection[str]) -> list[str]:
        for j, capability in enumerate(self.required_capabilities):
            if capability not in supported:
                raise ConfigError(
                    f"{path}.required_capabilities.{j}",
                    f"missing capability: {capability}",
                )
        warnings = []
        for capability, fallback in self.optional_capabilities.items():
            if capability in supported:
                continue
            field = f"{path}.optional_capabilities.{capability}"
            if fallback != "skip":
                raise ConfigError(field, "unsupported capability")
            safe_field = (
                ".".join(identifier(part) for part in path.split("."))
                + f".optional_capabilities.{identifier(capability)}"
            )
            warnings.append(f"{safe_field}: unsupported capability, skipped")
        return warnings


type GenerationCapability = Literal["tools", "streaming", "structured_output"]


class LLMComponent(Component, CapabilityPolicy[GenerationCapability]):
    context_tokens: PositiveInt | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    capabilities: Capabilities = Capabilities()
    deployment: str | None = Field(default=None, exclude_if=lambda value: value is None)


class Providers(Settings):
    embedding: dict[str, EmbeddingComponent]
    vector_store: dict[str, Component]
    llm: dict[str, LLMComponent] = {}
    reranker: dict[str, Component] = {}


class Splitter(Settings):
    provider: Literal["structure_aware", "recursive"] = "structure_aware"
    chunk_size: PositiveInt = 512
    overlap: NonNegativeInt = 64
    unit: Literal["tokens"] = "tokens"


class Ingestion(Settings):
    splitter: Splitter = Splitter()
    transform: Literal["metadata_enrichment", "none"] = "metadata_enrichment"
    cache: list[str] = ["file", "embedding"]
    publish: str = "auto_on_all_success"


class Route(Settings):
    provider: str
    top_k: PositiveInt
    timeout_ms: PositiveInt
    required: bool = False
    tokenizer: str | None = None
    tokenizer_fallback: Literal["cjk_mixed"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class Fusion(Settings):
    provider: Literal["rrf"] = "rrf"
    rank_constant: PositiveInt = 60
    top_k: PositiveInt = 20


class Reranker(Settings):
    batch_size: PositiveInt = 8
    timeout_ms: PositiveInt = 3000
    on_error: Literal["fail", "fallback"] = "fail"
    enabled: bool = False
    top_k: PositiveInt = 10


class Context(Settings):
    top_k: PositiveInt = 5
    max_tokens: PositiveInt = 4096


class Retrieval(Settings):
    allowed_collections: list[str] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    execution: Literal["parallel", "serial"] = "parallel"
    min_successful_routes: PositiveInt = 1
    routes: list[Route] = [
        Route(provider="dense", top_k=30, timeout_ms=3000),
        Route(provider="bm25", top_k=30, timeout_ms=1000, tokenizer="cjk_mixed"),
    ]
    fusion: Fusion = Fusion()
    reranker: Reranker = Reranker()
    context: Context = Context()


class MCP(Settings):
    port: int = Field(default=8000, ge=1, le=65535)
    transport: Literal["stdio", "http"] = "stdio"
    expose_ask: bool = False
    host: str = "127.0.0.1"


class Evaluator(Settings):
    provider: str
    enabled: bool


class Evaluation(Settings):
    evaluators: list[Evaluator] = [Evaluator(provider="custom", enabled=True)]
    evidence_threshold: float = Field(default=1.0, ge=0, le=1)
    strict_routes: bool = True


class Capture(Settings):
    query: str = "redacted"
    chunk_content: bool = False
    prompt: bool = False
    response: bool = False


class Observability(Settings):
    backend: str = "sqlite"
    trace_level: str = "standard"
    capture: Capture = Capture()
    retention_days: PositiveInt = 30
    export_jsonl: bool = False

    @property
    def log_jsonl(self) -> bool:
        return self.export_jsonl or self.backend == "jsonl"


class Runtime(Settings):
    started_at: str | None = None
    temp_dir: str | None = None


class Plugin(CapabilityPolicy[str]):
    category: str
    name: str
    version: str
    implementation: str
    enabled: bool
    params: dict[str, JsonValue] = {}


class QuestionGeneration(Settings):
    default_count: PositiveInt = 5
    max_count: PositiveInt = 20
    batch_size: PositiveInt = 5
    input_tokens: PositiveInt = 8192
    output_tokens: PositiveInt = 4096
    timeout_ms: PositiveInt = 60000


class Config(Settings):
    question_generation: QuestionGeneration = Field(
        default_factory=QuestionGeneration,
        exclude_if=lambda v: v == QuestionGeneration(),
    )
    plugins: list[Plugin] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    runtime: Runtime = Field(default_factory=Runtime, exclude=True, repr=False)
    schema_version: Literal["1"] = "1"
    profile: Literal["demo", "local", "cloud", "test"]
    workspace: str
    allow_network: bool = False
    features: Features = Features()
    active: Active
    models: dict[str, Model]
    providers: Providers
    ingestion: Ingestion = Ingestion()
    retrieval: Retrieval = Retrieval()
    mcp: MCP = MCP()
    evaluation: Evaluation = Evaluation()
    observability: Observability = Observability()

    @property
    def components(self) -> dict[str, Component]:
        selected = {
            "embedding": self.providers.embedding[self.active.embedding],
            "vector_store": self.providers.vector_store[self.active.vector_store],
        }
        if self.features.generation:
            if not self.active.llm:
                raise ConfigError("active.llm", "select a generation provider")
            selected["llm"] = self.providers.llm[self.active.llm]
        if self.retrieval.reranker.enabled:
            if not self.active.reranker:
                raise ConfigError("active.reranker", "select a reranker")
            selected["reranker"] = self.providers.reranker[self.active.reranker]
        return selected

    @property
    def fingerprint(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @property
    def summary(self) -> dict[str, Any]:
        components = {}
        for category, component in self.components.items():
            info = {
                "alias": getattr(self.active, category),
                "provider": component.provider,
            }
            if component.model_ref:
                model = self.models[component.model_ref]
                info.update(model=model.name, revision=model.revision)
            components[category] = info
        return {
            "profile": self.profile,
            "components": components,
            "fingerprint": self.fingerprint,
        }
