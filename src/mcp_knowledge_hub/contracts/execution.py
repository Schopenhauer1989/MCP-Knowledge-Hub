from enum import StrEnum
from threading import Event
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PrivateAttr,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from .base import Contract, FrozenJson, FrozenMap
from .documents import SourceRange
from .query import Candidate, SearchFilters


class ContractError(Contract):
    code: str
    stage: str
    retryable: bool
    safe_message: str
    trace_id: str


type SkipReason = Literal["unchanged", "unsupported_format", "symlink", "not_file"]


class IngestProgress(Contract):
    status: Literal["pending", "skipped", "staged", "failed", "published"] | None = None
    failure_stage: (
        Literal["load", "parse", "checkpoint", "split", "encode", "upsert"] | None
    ) = None
    document_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    version_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    chunks: NonNegativeInt = 0
    encoded: NonNegativeInt = 0
    cache_hits: NonNegativeInt = 0
    written: NonNegativeInt = 0
    reason: SkipReason | None = None


type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]

type ChunkId = Digest
type ReferenceId = Annotated[
    str,
    Field(pattern=r"^[a-f0-9]{64}:[a-f0-9]{64}(,[a-f0-9]{64})*(:[1-9][0-9]{0,15})?$"),
]


class EvidenceReference(Contract):
    evidence_id: ReferenceId
    document_version_id: ChunkId
    source_ranges: tuple[SourceRange, ...] = Field(min_length=1)


class ContextHit(Contract):
    reference: EvidenceReference | None = None
    chunk_ids: tuple[ChunkId, ...] = Field(min_length=1)
    omitted_chunk_ids: tuple[ChunkId, ...] = ()
    rank: int | None = Field(default=None, gt=0)
    tokens_used: NonNegativeInt = 0
    truncated: bool = False
    reason: Literal["top_k", "max_tokens"] | None = None

    @property
    def retention(self) -> Literal["retained", "dropped", "missing_record"]:
        if self.rank is not None and self.reference is not None:
            return "retained"
        if (
            self.rank is None
            and self.reference is None
            and self.reason
            and not self.truncated
        ):
            return "dropped"
        return "missing_record"

    @property
    def visible_chunk_ids(self) -> tuple[str, ...]:
        return tuple(
            chunk for chunk in self.chunk_ids if chunk not in self.omitted_chunk_ids
        )


class ContextProgress(Contract):
    top_k: int = Field(gt=0)
    max_tokens: int = Field(gt=0)
    hits: tuple[ContextHit, ...]


class RouteHit(Contract):
    chunk_id: ChunkId
    rank: int = Field(gt=0)
    score: float


class RouteProgress(Contract):
    candidate_count: NonNegativeInt
    hits: tuple[RouteHit, ...]
    minimum: float | None = None
    median: float | None = None
    maximum: float | None = None

    @model_serializer(mode="wrap")
    def include_distribution(self, serialize: SerializerFunctionWrapHandler):
        fields = serialize(self)
        fields.update(minimum=self.minimum, median=self.median, maximum=self.maximum)
        return fields


class RerankHit(Contract):
    chunk_id: str
    rank: int = Field(gt=0)
    score: float | None = None
    original_rank: int = Field(gt=0)
    drop_reason: Literal["top_k"] | None = None


class RerankProgress(Contract):
    top_k: int = Field(gt=0)
    hits: tuple[RerankHit, ...]


class FusionHit(RouteHit):
    drop_reason: Literal["top_k"] | None = None
    contributions: FrozenMap[float]

    @model_validator(mode="after")
    def check_routes(self) -> Self:
        if not self.contributions.keys() <= {"dense", "bm25"}:
            raise ValueError("Unknown route")
        return self


type FilterSources = FrozenMap[Literal["request", "configuration", "explicit"]]


class PipelineLink(Contract):
    run_id: str = Field(min_length=1)
    parent_run_id: str = Field(min_length=1)
    attempt: int = Field(gt=0)
    variant_id: str = Field(min_length=1)


class AgentReason(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    CONFLICTING = "CONFLICTING"
    INSUFFICIENT = "INSUFFICIENT"
    NO_NEW_EVIDENCE = "NO_NEW_EVIDENCE"
    REPEATED_QUERY = "REPEATED_QUERY"
    ERROR = "ERROR"
    REPLAY = "REPLAY"
    ACCESS_DENIED = "ACCESS_DENIED"
    TOOL_DENIED = "TOOL_DENIED"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    TOOL_LIMIT = "TOOL_LIMIT"
    SEARCH_LIMIT = "SEARCH_LIMIT"
    TEXT_LIMIT = "TEXT_LIMIT"
    ROUND_LIMIT = "ROUND_LIMIT"
    TOKEN_LIMIT = "TOKEN_LIMIT"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"
    TOOL_FAILED = "TOOL_FAILED"
    EVIDENCE_UNAVAILABLE = "EVIDENCE_UNAVAILABLE"
    NO_SNAPSHOT = "NO_SNAPSHOT"
    MODEL_FAILED = "MODEL_FAILED"


type AnswerStatus = Literal[
    "complete", "partial", "conflicting", "insufficient", "error"
]


class AgentDecision(Contract):
    status: AnswerStatus | None = None
    degraded: bool = False
    gaps: tuple[Digest, ...] = ()
    rewrite_chars: NonNegativeInt | None = None


class AgentProgress(AgentDecision):
    citations: tuple[ReferenceId, ...] = ()
    reason: AgentReason | None = None
    searches: NonNegativeInt
    tools: NonNegativeInt
    rounds: NonNegativeInt
    tokens: NonNegativeInt
    text_chars: NonNegativeInt
    argument_chars: NonNegativeInt | None = None


class Usage(Contract):
    input_tokens: NonNegativeInt
    output_tokens: NonNegativeInt
    total_tokens: NonNegativeInt | None = None

    @property
    def budget_tokens(self) -> int:
        return max(self.input_tokens + self.output_tokens, self.total_tokens or 0)


class AnswerProgress(Contract):
    status: Literal["complete", "insufficient", "error"]
    usage: Usage | None = None
    citations: tuple[ReferenceId, ...] = ()


class TraceEvent(Contract):
    answer: AnswerProgress | None = None
    agent: AgentProgress | None = None
    pipeline_trace_id: str | None = None
    parent_run_id: str | None = None
    attempt: int | None = Field(default=None, gt=0)
    variant_id: str | None = None
    metrics: FrozenMap[int | float | bool] | None = None
    display_schema: FrozenMap[FrozenJson] | None = None
    filter_sources: FilterSources | None = None

    @field_validator("filter_sources")
    @classmethod
    def safe_fields(cls, sources: FilterSources | None) -> FilterSources | None:
        if sources and sources.keys() - SearchFilters.model_fields.keys() - {
            "collection_id",
            "allowed_collections",
        }:
            raise ValueError("Unknown filter")
        return sources

    context: ContextProgress | None = None
    bm25: RouteProgress | None = None
    fusion: tuple[FusionHit, ...] | None = None
    rerank: RerankProgress | None = None
    dense: RouteProgress | None = None
    ingest: IngestProgress | None = None
    trace_id: str
    event_id: str
    seq: NonNegativeInt
    span_id: str
    parent_span_id: str | None = None
    stage: str
    kind: str
    timestamp: AwareDatetime
    duration_ms: NonNegativeFloat | None = None
    error: ContractError | None = None
    incomplete: bool = False
    run_id: str | None = None
    snapshot_id: str | None = None
    config_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    component_id: str | None = None
    component_version: str | None = None
    top_k: int | None = Field(default=None, ge=0)
    references: FrozenMap[EvidenceReference] | None = None

    @field_validator("references")
    @classmethod
    def single_chunk(
        cls, refs: FrozenMap[EvidenceReference] | None
    ) -> FrozenMap[EvidenceReference] | None:
        if refs and any(
            ref.evidence_id.split(":", 1)[1] != key or len(key) != 64
            for key, ref in refs.items()
        ):
            raise ValueError("Expected a single reference per chunk")
        return refs

    query_length: NonNegativeInt | None = None
    source_ranges: tuple[SourceRange, ...] = ()

    @property
    def route(self) -> RouteProgress | None:
        return self.dense or self.bm25

    @property
    def ranked_hits(self) -> tuple[FusionHit, ...] | tuple[RerankHit, ...] | None:
        return self.rerank.hits if self.rerank else self.fusion


class Trace(Contract):
    trace_id: str
    run_id: str | None = None
    status: str = Field(pattern=r"\S")
    events: tuple[TraceEvent, ...] = ()


class ExecutionContext(Contract):
    trace_id: str
    run_id: str | None = None
    snapshot_id: str | None = None
    _cancellation: Event = PrivateAttr(default_factory=Event)

    @property
    def cancellation(self) -> Event:
        return self._cancellation


RERANK_ERRORS = {
    "CANCELLED": "Reranking cancelled",
    "RERANK_FAILED": "Reranking inference failed",
    "INVALID_CANDIDATES": "Expected unique chunk IDs with matching text",
    "TIMEOUT": "Reranking timed out",
    "MODEL_UNAVAILABLE": "Check local Cross-Encoder weights and tokenizer",
    "INVALID_PERMUTATION": "Expected every candidate ID exactly once",
    "INVALID_SCORES": "Expected one finite score per candidate",
}


class RerankResult(Contract):
    status: Literal["skipped", "success", "degraded"]
    error: ContractError | None = None
    candidates: tuple[Candidate, ...]
