from typing import Literal, NamedTuple

from pydantic import Field

from .base import Contract
from .documents import ChunkSet, Document
from .embedding import EmbeddingSpace
from .execution import ContractError, SkipReason


class VectorHit(Contract):
    chunk_id: str
    score: float


class DenseIndexRef(Contract):
    collection_id: str = Field(min_length=1)
    generation: str = Field(min_length=1)
    build_fingerprint: str = Field(min_length=1)
    space: EmbeddingSpace
    index_ref: str = Field(min_length=1)


class VectorStoreError(RuntimeError):
    def __init__(self, error: ContractError):
        self.error = error
        super().__init__(error.safe_message)


class SnapshotMember(Contract):
    document: Document
    chunk_set: ChunkSet


class Generation(Contract):
    parent: str | None
    run_id: str
    build: DenseIndexRef
    members: tuple[SnapshotMember, ...]


class Snapshot(Generation):
    published_at: str
    sparse_fingerprint: str | None = None


class Checkpoint(Contract):
    attempts: int = Field(default=1, ge=0)
    trace_id: str
    document_id: str
    version_id: str | None
    status: Literal["pending", "skipped", "loaded", "staged", "failed", "published"]
    error: ContractError | None = None


class ParentConflict(RuntimeError):
    pass


class JobDocument(Checkpoint):
    source_key: str
    reason: SkipReason | None = None


class ProcessingFingerprints(NamedTuple):
    embedding: str
    splitter: str
    tokenizer: str | None


class IngestJob(Contract):
    run_id: str
    trace_id: str
    generation: str
    collection_id: str
    parent: str | None
    processing: ProcessingFingerprints
    status: Literal[
        "discarded",
        "interrupted",
        "running",
        "partial",
        "cancelled",
        "failed",
        "published",
    ] = "running"
    documents: tuple[JobDocument, ...]
    error: ContractError | None = None


class JobError(ValueError):
    pass


class JobCancelled(RuntimeError):
    pass


class PartialPublication(Contract):
    publish: tuple[str, ...]
    retain: tuple[str, ...]
    exclude: tuple[str, ...]
    confirmation: str
