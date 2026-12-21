from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

from ..contracts import (
    Candidate,
    Chunk,
    ContextItem,
    ContractError,
    EmbeddingSpace,
    EmbeddingVector,
    ExecutionContext,
    Query,
    QueryResult,
)
from ..contracts.storage import Snapshot, SnapshotMember, VectorStoreError
from ..infrastructure.workspace import Workspace
from ..observability import EventDispatcher, NoOpTracer, Span, Tracer


class QueryEncoder(Protocol):
    def embed_query(
        self, text: str, context: ExecutionContext, *, expected_space: EmbeddingSpace
    ) -> EmbeddingVector | ContractError: ...


@dataclass(frozen=True)
class EvidenceId:
    set_id: str
    chunk_id: str

    def __str__(self) -> str:
        return f"{self.set_id}:{self.chunk_id}"

    @classmethod
    def parse(cls, value: str) -> "EvidenceId":
        set_id, chunk_id = value.split(":")
        return cls(set_id, chunk_id)


def excerpt(member: SnapshotMember, chunk: Chunk) -> ContextItem:
    path = chunk.metadata.get("heading_path")
    title = " / ".join(str(part) for part in path) if isinstance(path, tuple) else ""
    return ContextItem(
        evidence_id=str(EvidenceId(chunk.chunk_set_id, chunk.id)),
        collection_id=member.document.collection_id,
        title=title or member.document.source_key,
        document_version_id=chunk.document_version_id,
        source_ranges=chunk.source_ranges,
        chunk_ids=(chunk.id,),
        text=chunk.original_text,
        truncated=False,
    )


def check_access(
    collection_id: str, allowed: list[str] | None, trace_id: str
) -> ContractError | None:
    if allowed is None or collection_id in allowed:
        return None
    return ContractError(
        code="ACCESS_DENIED",
        stage="access",
        retryable=False,
        trace_id=trace_id,
        safe_message="Collection access denied",
    )


def read_evidence(
    workspace: Workspace, evidence_id: str, allowed: list[str] | None
) -> ContextItem | ContractError:
    trace_id = uuid4().hex
    try:
        ref = EvidenceId.parse(evidence_id)
        member = workspace.manifest.published_member(ref.set_id)
        if denied := check_access(member.document.collection_id, allowed, trace_id):
            return denied
        chunk = next(c for c in member.chunk_set.chunks if c.id == ref.chunk_id)
        item = excerpt(member, chunk)
        item.verify_source(workspace.manifest.read_version(item.document_version_id))
        return item
    except (KeyError, ValueError, OSError, StopIteration):
        return ContractError(
            code="EVIDENCE_UNAVAILABLE",
            stage="read",
            retryable=False,
            trace_id=trace_id,
            safe_message="Published source unavailable",
        )


def store_error(trace_id: str, stage: str, message: str) -> ContractError:
    return ContractError(
        code="STORE_FAILURE",
        stage=stage,
        trace_id=trace_id,
        retryable=False,
        safe_message=message,
    )


def pin_snapshot(
    workspace: Workspace, collection_id: str, allowed: list[str] | None, trace_id: str
) -> Snapshot | ContractError:
    if denied := check_access(collection_id, allowed, trace_id):
        return denied
    try:
        snapshot = workspace.manifest.active_snapshot(collection_id)
    except Exception:
        return store_error(trace_id, "snapshot", "Cannot read published snapshot")
    if snapshot is None:
        return ContractError(
            code="NO_SNAPSHOT",
            stage="snapshot",
            trace_id=trace_id,
            retryable=False,
            safe_message="No published snapshot",
        )
    return snapshot


def search(
    workspace: Workspace,
    encoder: QueryEncoder,
    text: str,
    collection_id: str,
    limit: int,
    context_limit: int,
    allowed: list[str] | None,
    tracer: Tracer | NoOpTracer,
    dispatcher: EventDispatcher,
) -> QueryResult | ContractError:
    trace_id = uuid4().hex
    snapshot = pin_snapshot(workspace, collection_id, allowed, trace_id)
    if isinstance(snapshot, ContractError):
        return tracer.trace(
            ExecutionContext(trace_id=trace_id), dispatcher, lambda _: snapshot
        )
    build = snapshot.build
    context = ExecutionContext(trace_id=trace_id, snapshot_id=build.generation)
    query = Query(text=text, collection_id=collection_id, snapshot_id=build.generation)

    chunks = {
        chunk.id: (member, chunk)
        for member in snapshot.members
        for chunk in member.chunk_set.chunks
    }

    def dense(span: Span, vector: EmbeddingVector):
        try:
            index = workspace.open_index(collection_id, build.generation)
            hits = index.search(vector, context, limit=limit)
        except VectorStoreError as exc:
            return exc.error
        except Exception:
            return store_error(trace_id, "dense", "Cannot open published index")
        if any(hit.chunk_id not in chunks for hit in hits):
            return store_error(
                trace_id, "dense", "Index does not match published snapshot"
            )
        candidates = tuple(
            Candidate(
                chunk_id=hit.chunk_id,
                route_ranks={"dense": rank},
                scores={"dense": hit.score},
                stage_rank=rank,
            )
            for rank, hit in enumerate(hits, 1)
        )
        span.record_dense(candidates)
        return candidates

    def assemble(candidates: tuple[Candidate, ...]):
        return QueryResult(
            trace_id=trace_id,
            snapshot_id=build.generation,
            status="success",
            candidates=candidates,
            context=tuple(
                excerpt(*chunks[c.chunk_id]) for c in candidates[:context_limit]
            ),
        )

    def execute(root: Span):
        vector = root.run(
            "embed_query",
            lambda _: encoder.embed_query(
                query.text, context, expected_space=build.space
            ),
            component_version=build.space.revision,
        )
        if isinstance(vector, ContractError):
            return vector
        candidates = root.run("dense", lambda span: dense(span, vector))
        if isinstance(candidates, ContractError):
            return candidates
        return root.run("context", lambda _: assemble(candidates))

    return tracer.trace(context, dispatcher, execute, query=query)
