from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal, Protocol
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
from ..contracts.query import SearchFilters
from ..contracts.storage import Snapshot, SnapshotMember
from ..core.bm25 import Tokenizer
from ..core.fusion import ReciprocalRankFusion
from ..infrastructure.workspace import Workspace
from ..observability import EventDispatcher, NoOpTracer, Span, Tracer
from .routes import Deadline, RetrievalPolicy, Route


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
    policy: RetrievalPolicy,
    tokenizer: Tokenizer | None,
    fusion: ReciprocalRankFusion,
    context_limit: int,
    allowed: list[str] | None,
    filters: SearchFilters,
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
    original = Query(
        text=text, collection_id=collection_id, snapshot_id=build.generation
    )
    normalized = text.strip()

    chunks = {
        chunk.id: (member, chunk)
        for member in snapshot.members
        if member.document.collection_id == collection_id
        and filters.source_key in (None, member.document.source_key)
        and filters.source_id in (None, member.document.source_id)
        and filters.document_id in (None, member.document.id)
        for chunk in member.chunk_set.chunks
        if filters.document_version_id in (None, chunk.document_version_id)
        and filters.chunk_id in (None, chunk.id)
    }
    domain = frozenset(chunks)

    sources: dict[str, Literal["request", "configuration", "explicit"]] = {
        "collection_id": "request"
    }
    if allowed is not None:
        sources["allowed_collections"] = "configuration"
    for field in filters.model_fields_set:
        sources[field] = "explicit"

    def encode(deadline: Deadline):
        return encoder.embed_query(
            normalized, deadline.context, expected_space=build.space
        )

    def dense(deadline: Deadline, vector: EmbeddingVector):
        index = workspace.open_index(collection_id, build.generation)
        hits = index.search(
            vector, deadline.context, limit=deadline.route.top_k, domain=domain
        )
        return tuple(
            Candidate(
                chunk_id=hit.chunk_id,
                route_ranks={"dense": rank},
                scores={"dense": hit.score},
                stage_rank=rank,
            )
            for rank, hit in enumerate(hits, 1)
        )

    def retrieve(deadline: Deadline, vector: EmbeddingVector | None):
        if deadline.route.provider == "dense":
            encoded = vector if vector is not None else encode(deadline)
            if isinstance(encoded, ContractError):
                return encoded
            return dense(deadline, encoded)
        if tokenizer is None or snapshot.sparse_fingerprint != tokenizer.fingerprint:
            return store_error(trace_id, "bm25", "Incompatible sparse index")
        index = workspace.sparse.open(collection_id, build.generation, tokenizer)
        return index.retrieve(normalized, limit=deadline.route.top_k, domain=domain)

    def execute(root: Span):
        hybrid = len(policy.routes) > 1

        def run_route(route: Route):
            deadline = Deadline(route, context)
            vector = None
            if not hybrid:
                vector = root.run(
                    "embed_query",
                    lambda _: deadline.run(lambda: encode(deadline)),
                    component_version=build.space.revision,
                )
                if isinstance(vector, ContractError):
                    return vector

            def observe(span: Span):
                hits = deadline.run(lambda: retrieve(deadline, vector))
                if isinstance(hits, ContractError):
                    return hits
                if any(hit.chunk_id not in domain for hit in hits):
                    return store_error(
                        trace_id, route.provider, "Hit outside candidate domain"
                    )
                span.record_route(route.provider, hits)
                return hits

            return root.run(
                route.provider,
                observe,
                filter_sources=sources,
                component_version=build.space.revision
                if route.provider == "dense"
                else snapshot.sparse_fingerprint,
            )

        if policy.execution == "parallel" and hybrid:
            with ThreadPoolExecutor(max_workers=len(policy.routes)) as executor:
                results = tuple(executor.map(run_route, policy.routes))
        else:
            results = tuple(map(run_route, policy.routes))

        successful = {}
        failures = {}
        for route, outcome in zip(policy.routes, results, strict=True):
            if isinstance(outcome, ContractError):
                failures[route.provider] = outcome
            else:
                successful[route.provider] = outcome

        for route in policy.routes:
            if route.required and route.provider in failures:
                return failures[route.provider]
        if not successful:
            return next(iter(failures.values()))
        if len(successful) < policy.min_successful_routes:
            return ContractError(
                code="INSUFFICIENT_ROUTES",
                stage="retrieval",
                trace_id=trace_id,
                retryable=False,
                safe_message="Too few successful retrieval routes",
            )

        def fuse(span: Span):
            merged = fusion.fuse(successful)
            span.record_fusion(merged)
            return merged

        candidates = root.run("fusion", fuse) if hybrid else successful["dense"]
        return root.run(
            "context",
            lambda _: QueryResult(
                trace_id=trace_id,
                snapshot_id=build.generation,
                status="degraded" if failures else "success",
                failed_routes={name: error.code for name, error in failures.items()},
                evaluation_eligible=not (failures and policy.strict_routes),
                candidates=candidates,
                context=tuple(
                    excerpt(*chunks[c.chunk_id]) for c in candidates[:context_limit]
                ),
            ),
        )

    return tracer.trace(context, dispatcher, execute, query=original)
