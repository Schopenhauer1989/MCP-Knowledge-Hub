from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import Literal, Protocol
from uuid import uuid4

from ..contracts import (
    Candidate,
    ContextItem,
    ContractError,
    EmbeddingSpace,
    EmbeddingVector,
    ExecutionContext,
    Query,
    QueryResult,
)
from ..contracts.embedding import ModelUnavailable
from ..contracts.execution import EvidenceReference
from ..contracts.query import SearchFilters
from ..contracts.storage import Snapshot
from ..core.bm25 import Tokenizer
from ..core.evidence import ContextBudget, EvidenceId, excerpt, group_overlapping_chunks
from ..core.fusion import ReciprocalRankFusion
from ..infrastructure.workspace import Workspace
from ..observability import EventDispatcher, NoOpTracer, Span, Tracer
from .reranking import Reranker
from .routes import Deadline, RetrievalPolicy, Route


class QueryEncoder(Protocol):
    @property
    def space(self) -> EmbeddingSpace: ...

    def fit_prefix(self, text: str, max_tokens: int) -> tuple[int, int]: ...

    def embed_query(
        self, text: str, context: ExecutionContext, *, expected_space: EmbeddingSpace
    ) -> EmbeddingVector | ContractError: ...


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
        with workspace.lease():
            ref = EvidenceId.parse(evidence_id)
            member = workspace.manifest.published_member(ref.set_id)
            if denied := check_access(member.document.collection_id, allowed, trace_id):
                return denied.model_copy(update={"safe_message": "原文不可用"})
            chunks = {c.id: c for c in member.chunk_set.chunks}
            if len(set(ref.chunk_ids)) != len(ref.chunk_ids):
                raise ValueError("Repeated chunk")
            group = tuple(chunks[key] for key in ref.chunk_ids)
            if len(group_overlapping_chunks(group)) != 1:
                raise ValueError("Disconnected evidence")
            item = excerpt(member, group, ref.length)
            item.verify_source(
                workspace.manifest.read_version(item.document_version_id)
            )
            return item
    except (KeyError, ValueError, OSError):
        return ContractError(
            code="EVIDENCE_UNAVAILABLE",
            stage="read",
            retryable=False,
            trace_id=trace_id,
            safe_message="原文不可用",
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
    workspace: Workspace,
    collection_id: str,
    allowed: list[str] | None,
    trace_id: str,
    pinned: Snapshot | None = None,
) -> Snapshot | ContractError:
    if denied := check_access(collection_id, allowed, trace_id):
        return denied
    if pinned is not None:
        if pinned.build.collection_id != collection_id:
            return store_error(trace_id, "snapshot", "Collection mismatch")
        return pinned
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


def searchable_chunks(snapshot: Snapshot, collection_id: str, filters: SearchFilters):
    return {
        chunk.id: (member, chunk)
        for member in snapshot.members
        if member.document.collection_id == collection_id
        and filters.matches_document(member.document)
        for chunk in member.chunk_set.chunks
        if filters.document_version_id in (None, chunk.document_version_id)
        and filters.chunk_id in (None, chunk.id)
    }


def search[T = QueryResult](
    workspace: Workspace,
    encoder: QueryEncoder,
    text: str,
    collection_id: str,
    policy: RetrievalPolicy,
    tokenizer: Tokenizer | None,
    fusion: ReciprocalRankFusion,
    reranker: Reranker | None,
    budget: ContextBudget,
    allowed: list[str] | None,
    filters: SearchFilters,
    tracer: Tracer | NoOpTracer,
    dispatcher: EventDispatcher,
    cancellation: Event | None = None,
    run_id: str | None = None,
    pinned: Snapshot | None = None,
    *,
    finalize: Callable[[QueryResult, ExecutionContext, Span], T] | None = None,
    authorize: Callable[[], None] | None = None,
) -> QueryResult | T | ContractError:
    trace_id = uuid4().hex
    snapshot = pin_snapshot(workspace, collection_id, allowed, trace_id, pinned)
    if isinstance(snapshot, ContractError):
        return tracer.trace(
            ExecutionContext(trace_id=trace_id, run_id=run_id),
            dispatcher,
            lambda _: snapshot,
            query=Query(text=text, collection_id=collection_id, snapshot_id=""),
        )
    build = snapshot.build
    context = ExecutionContext(
        trace_id=trace_id, run_id=run_id, snapshot_id=build.generation
    )
    original = Query(
        text=text, collection_id=collection_id, snapshot_id=build.generation
    )
    normalized = text.strip()

    chunks = searchable_chunks(snapshot, collection_id, filters)
    domain = frozenset(chunks)

    sources: dict[str, Literal["request", "configuration", "explicit"]] = {
        "collection_id": "request"
    }
    if allowed is not None:
        sources["allowed_collections"] = "configuration"
    for field in filters.model_fields_set:
        sources[field] = "explicit"

    def cancelled():
        if cancellation is not None and cancellation.is_set():
            return ContractError(
                code="CANCELLED",
                stage="retrieval",
                retryable=False,
                trace_id=trace_id,
                safe_message="Search cancelled",
            )

    def check_query():
        if authorize:
            try:
                authorize()
            except Exception:
                return ContractError(
                    code="ACCESS_DENIED",
                    stage="access",
                    retryable=False,
                    trace_id=trace_id,
                    safe_message="Cannot verify query access",
                )

    def encode(deadline: Deadline):
        if error := check_query():
            return error
        return encoder.embed_query(
            normalized, deadline.context, expected_space=build.space
        )

    def dense(deadline: Deadline, vector: EmbeddingVector):
        if error := cancelled():
            return error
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

    def reference(chunk_id: str) -> EvidenceReference:
        chunk = chunks[chunk_id][1]
        return EvidenceReference(
            evidence_id=str(EvidenceId(chunk.chunk_set_id, (chunk.id,))),
            document_version_id=chunk.document_version_id,
            source_ranges=chunk.source_ranges,
        )

    def revoked(candidates: tuple[Candidate, ...]) -> ContractError | None:
        if error := check_query():
            return error
        try:
            deleted = workspace.manifest.any_revoked(
                {chunks[hit.chunk_id][1].document_version_id for hit in candidates}
            )
        except Exception:
            return store_error(trace_id, "access", "Cannot verify search result access")
        if deleted:
            return ContractError(
                code="EVIDENCE_UNAVAILABLE",
                stage="access",
                retryable=False,
                trace_id=trace_id,
                safe_message="A search result has been deleted",
            )

    visible_candidates: tuple[Candidate, ...] = ()

    def execute(root: Span):
        nonlocal visible_candidates
        if mismatch := encoder.space.check_index(build.space, "embed_query", trace_id):
            return mismatch
        hybrid = len(policy.routes) > 1

        def run_route(route: Route):
            if error := cancelled():
                return error
            deadline = Deadline(route, context)
            vector = None
            if not hybrid and route.provider == "dense":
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
                span.record_route(route.provider, hits, reference)
                return hits

            return root.run(
                route.provider,
                observe,
                filter_sources=sources,
                top_k=route.top_k,
                component_version=build.space.revision
                if route.provider == "dense"
                else snapshot.sparse_fingerprint,
            )

        if policy.execution == "parallel" and hybrid:
            with ThreadPoolExecutor(max_workers=len(policy.routes)) as executor:
                results = tuple(executor.map(run_route, policy.routes))
        else:
            results = tuple(map(run_route, policy.routes))

        if error := cancelled():
            return error
        successful = {}
        failures = {}
        for route, outcome in zip(policy.routes, results, strict=True):
            if isinstance(outcome, ContractError):
                if outcome.stage == "access":
                    return outcome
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
            return fusion.fuse(successful, observe=span.record_fusion)

        candidates = (
            root.run("fusion", fuse)
            if hybrid
            else successful[policy.routes[0].provider]
        )
        warnings = ()
        if reranker is not None:
            ranked = reranker.rerank(
                normalized,
                candidates,
                texts={
                    c.chunk_id: chunks[c.chunk_id][1].original_text for c in candidates
                },
                context=context,
                parent=root,
                authorize=revoked,
            )
            if isinstance(ranked, ContractError):
                return ranked
            candidates = ranked.candidates
            if ranked.error:
                warnings = (f"rerank: {ranked.error.code}",)
        degraded = bool(failures or warnings)

        def assemble(span: Span):
            if error := cancelled():
                return error
            try:
                items, progress = budget.pack(candidates, chunks, encoder.fit_prefix)
            except ModelUnavailable:
                return ContractError(
                    code="MODEL_UNAVAILABLE",
                    stage="context",
                    retryable=False,
                    trace_id=trace_id,
                    safe_message="Context tokenizer unavailable",
                )
            span.record_context(progress, items)
            return QueryResult(
                trace_id=trace_id,
                snapshot_id=build.generation,
                status="degraded" if degraded else "success",
                warnings=warnings,
                failed_routes={name: error.code for name, error in failures.items()},
                evaluation_eligible=not (degraded and policy.strict_routes),
                candidates=candidates,
                context=items,
                tokens_used=sum(hit.tokens_used for hit in progress.hits),
            )

        retrieved = root.run("context", assemble)
        if isinstance(retrieved, ContractError):
            return retrieved
        visible_candidates = retrieved.candidates
        if error := revoked(visible_candidates):
            return error
        return finalize(retrieved, context, root) if finalize is not None else retrieved

    result = tracer.trace(context, dispatcher, execute, query=original)
    if not isinstance(result, ContractError) and (error := revoked(visible_candidates)):
        dispatcher.record_delivery_failure(error)
        return error
    return result
