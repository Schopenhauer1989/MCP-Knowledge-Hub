from threading import Event
from typing import Literal

from pydantic import AwareDatetime, Field, NonNegativeFloat, NonNegativeInt, PrivateAttr

from .base import Contract
from .documents import SourceRange


class ContractError(Contract):
    code: str
    stage: str
    retryable: bool
    safe_message: str
    trace_id: str


type SkipReason = Literal["unsupported_format", "symlink", "not_file"]


class IngestProgress(Contract):
    document_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    version_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    chunks: NonNegativeInt = 0
    encoded: NonNegativeInt = 0
    written: NonNegativeInt = 0
    reason: SkipReason | None = None


class DenseHit(Contract):
    chunk_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    rank: int = Field(gt=0)
    score: float


class DenseProgress(Contract):
    candidate_count: NonNegativeInt
    hits: tuple[DenseHit, ...]
    minimum: float | None = None
    median: float | None = None
    maximum: float | None = None


class TraceEvent(Contract):
    dense: DenseProgress | None = None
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
    component_version: str | None = None
    query_length: NonNegativeInt | None = None
    source_ranges: tuple[SourceRange, ...] = ()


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
