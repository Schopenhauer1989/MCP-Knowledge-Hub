from __future__ import annotations

import asyncio
import concurrent.futures
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from statistics import median
from threading import Lock
from typing import TypeVar
from uuid import uuid4

from ..contracts import (
    Candidate,
    ContextItem,
    ContractError,
    ExecutionContext,
    Query,
    QueryResult,
    SourceRange,
    StageData,
    TraceEvent,
)
from ..contracts.answer import AnswerResult, InsufficientEvidence
from ..contracts.base import FrozenJson, FrozenMap
from ..contracts.execution import (
    AnswerProgress,
    ContextProgress,
    EvidenceReference,
    FilterSources,
    FusionHit,
    IngestProgress,
    PipelineLink,
    RerankHit,
    RerankProgress,
    RerankResult,
    RouteHit,
    RouteProgress,
)
from .debug import LocalDebug
from .events import EventDispatcher
from .redaction import ERROR_KINDS

T = TypeVar("T")


class _Execution:
    def __init__(
        self,
        context: ExecutionContext,
        dispatcher: EventDispatcher,
        tracer: Tracer,
        query: Query | None,
    ):
        self.config_fingerprint = tracer.config_fingerprint
        self.query_length = len(query.text) if query else None
        self.monotonic = tracer.monotonic
        self.utc_now = tracer.utc_now
        self.lock = Lock()
        self.trace_id = context.trace_id
        self.run_id = context.run_id
        self.pipeline = tracer.pipeline
        self.pipeline_trace_id = (
            uuid4().hex if self.pipeline else context.trace_id if query else None
        )
        self.root_start = tracer.root_start
        self.snapshot_id = context.snapshot_id
        self.dispatcher = dispatcher
        self.seq = 0
        self.incomplete = False
        if tracer.debug and query:
            with self.observe():
                tracer.debug.capture(self.trace_id, query)

    @contextmanager
    def observe(self) -> Iterator[None]:
        with self.lock:
            try:
                yield
            except (Exception, asyncio.CancelledError):
                self.incomplete = True
                self.dispatcher.report_failure("tracer")

    def emit(
        self,
        span_id: str,
        parent: str | None,
        stage: str,
        kind: str,
        duration: float | None = None,
        error: ContractError | None = None,
        source_ranges: tuple[SourceRange, ...] = (),
        component_version: str | None = None,
        filter_sources: FilterSources | None = None,
        top_k: int | None = None,
        references: dict[str, EvidenceReference] | None = None,
        dense: RouteProgress | None = None,
        bm25: RouteProgress | None = None,
        fusion: tuple[FusionHit, ...] | None = None,
        rerank: RerankProgress | None = None,
        answer: AnswerProgress | None = None,
        context: ContextProgress | None = None,
        ingest: IngestProgress | None = None,
        display_schema: FrozenMap[FrozenJson] | None = None,
        output: StageData | None = None,
    ) -> None:
        self.seq += 1
        self.incomplete = not self.dispatcher.publish(
            TraceEvent(
                filter_sources=filter_sources,
                component_id=stage if parent else None,
                top_k=top_k,
                references=references,
                dense=dense,
                bm25=bm25,
                fusion=fusion,
                rerank=rerank,
                answer=answer,
                context=context,
                ingest=ingest,
                display_schema=display_schema,
                metrics={
                    k: v
                    for k, v in output.fields.items()
                    if isinstance(v, (int, float))
                }
                if output
                else None,
                incomplete=self.incomplete,
                config_fingerprint=self.config_fingerprint,
                component_version=component_version,
                run_id=self.run_id,
                pipeline_trace_id=self.pipeline_trace_id,
                parent_run_id=self.pipeline.parent_run_id if self.pipeline else None,
                attempt=self.pipeline.attempt if self.pipeline else None,
                variant_id=self.pipeline.variant_id if self.pipeline else None,
                snapshot_id=self.snapshot_id,
                query_length=self.query_length
                if parent is None and kind == "start"
                else None,
                source_ranges=source_ranges,
                trace_id=self.trace_id,
                event_id=uuid4().hex,
                seq=self.seq,
                span_id=span_id,
                parent_span_id=parent,
                stage=stage,
                kind=kind,
                duration_ms=duration,
                error=error,
                timestamp=self.root_start[1]
                if self.root_start and parent is None and kind == "start"
                else self.utc_now(),
            )
        )


class Span:
    def __init__(self, execution: _Execution | None, span_id: str | None = None):
        self._execution = execution
        self._id = span_id
        self._route: RouteProgress | None = None
        self._references: dict[str, EvidenceReference] | None = None
        self._top_k: int | None = None
        self._fusion: tuple[FusionHit, ...] | None = None
        self._rerank: RerankProgress | None = None

        self._context: ContextProgress | None = None

    def record_context(
        self, progress: ContextProgress, items: tuple[ContextItem, ...]
    ) -> None:
        if self._execution is None:
            return
        with self._execution.observe():
            hits = []
            for hit in progress.hits:
                if hit.rank is not None:
                    item = items[hit.rank - 1]
                    ref = EvidenceReference(
                        evidence_id=item.evidence_id,
                        document_version_id=item.document_version_id,
                        source_ranges=item.source_ranges,
                    )
                    hit = hit.model_copy(update={"reference": ref})
                hits.append(hit)
            self._context = progress.model_copy(update={"hits": tuple(hits)})

    def record_rerank(
        self, ranked: Sequence[tuple[Candidate, float | None]], top_k: int
    ) -> None:
        if self._execution is not None:
            with self._execution.observe():
                self._rerank = RerankProgress(
                    top_k=top_k,
                    hits=tuple(
                        RerankHit(
                            chunk_id=c.chunk_id,
                            original_rank=c.stage_rank,
                            rank=rank,
                            score=score,
                            drop_reason="top_k" if rank > top_k else None,
                        )
                        for rank, (c, score) in enumerate(ranked, 1)
                    ),
                )

    def record_fusion(self, candidates: tuple[Candidate, ...], top_k: int) -> None:
        if self._execution is not None:
            with self._execution.observe():
                self._top_k = top_k
                self._fusion = tuple(
                    FusionHit.model_validate(
                        {
                            "chunk_id": c.chunk_id,
                            "rank": c.stage_rank,
                            "drop_reason": "top_k" if c.stage_rank > top_k else None,
                            **c.extensions["rrf"],
                        }
                    )
                    for c in candidates
                )

    def record_route(
        self,
        route: str,
        candidates: tuple[Candidate, ...],
        reference: Callable[[str], EvidenceReference],
    ) -> None:
        if self._execution is None:
            return
        with self._execution.observe():
            hits = tuple(
                RouteHit(
                    chunk_id=c.chunk_id,
                    rank=c.route_ranks[route],
                    score=c.scores[route],
                )
                for c in candidates
            )
            self._references = {hit.chunk_id: reference(hit.chunk_id) for hit in hits}
            scores = [hit.score for hit in hits]
            self._route = RouteProgress(
                candidate_count=len(hits),
                hits=hits,
                minimum=min(scores, default=None),
                median=median(scores) if scores else None,
                maximum=max(scores, default=None),
            )

    def run(
        self,
        stage: str,
        operation: Callable[[Span], T],
        *,
        source_ranges: tuple[SourceRange, ...] = (),
        component_version: str | None = None,
        filter_sources: FilterSources | None = None,
        top_k: int | None = None,
        display_schema: FrozenMap[FrozenJson] | None = None,
    ) -> T:
        if self._execution is None:
            return operation(self)
        child_id = None
        with self._execution.observe():
            started = (
                self._execution.root_start[0]
                if self._execution.root_start and self._id is None
                else self._execution.monotonic()
            )
            child_id = uuid4().hex
            self._execution.emit(
                child_id,
                self._id,
                stage,
                "start",
                source_ranges=source_ranges,
                component_version=component_version,
                filter_sources=filter_sources,
                top_k=top_k,
            )
        if child_id is None:
            return operation(Span(None))
        kind = "failed"
        error = None
        child = Span(self._execution, child_id)
        output = None
        answer = None
        try:
            result = operation(child)
            if isinstance(result, (AnswerResult, InsufficientEvidence)):
                answer = result
            if isinstance(result, StageData):
                output = result
            if isinstance(result, ContractError):
                error = result
                kind = ERROR_KINDS.get(result.code, "failed")
            elif stage == "rerank" and isinstance(result, RerankResult):
                kind = result.status
                error = result.error
            elif (
                stage == "root"
                and isinstance(result, (QueryResult, RerankResult))
                and result.status == "degraded"
            ):
                kind = "degraded"
            else:
                kind = "success"
            return result
        except (asyncio.CancelledError, concurrent.futures.CancelledError):
            kind = "cancelled"
            raise
        except TimeoutError:
            kind = "timeout"
            raise
        finally:
            with self._execution.observe():
                duration = (self._execution.monotonic() - started) * 1000
                self._execution.emit(
                    child_id,
                    self._id,
                    stage,
                    kind,
                    duration,
                    error,
                    top_k=child._top_k if child._top_k is not None else top_k,
                    references=child._references,
                    filter_sources=filter_sources,
                    dense=child._route if stage == "dense" else None,
                    bm25=child._route if stage == "bm25" else None,
                    fusion=child._fusion,
                    rerank=child._rerank,
                    answer=AnswerProgress(
                        status=answer.status,
                        usage=answer.usage,
                        citations=tuple(c.evidence_id for c in answer.citations),
                    )
                    if answer
                    else AnswerProgress(status="error")
                    if error and error.stage == "generation"
                    else None,
                    context=child._context,
                    display_schema=display_schema,
                    output=output,
                    component_version=component_version,
                )


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Tracer:
    utc_now: Callable[[], datetime] = _utc_now
    monotonic: Callable[[], float] = time.monotonic
    debug: LocalDebug | None = None
    config_fingerprint: str | None = None
    pipeline: PipelineLink | None = None
    root_start: tuple[float, datetime] | None = None

    def trace(
        self,
        context: ExecutionContext,
        dispatcher: EventDispatcher,
        operation: Callable[[Span], T],
        *,
        query: Query | None = None,
    ) -> T:
        return Span(_Execution(context, dispatcher, self, query)).run("root", operation)


class NoOpTracer:
    def trace(
        self,
        context: ExecutionContext,
        dispatcher: EventDispatcher,
        operation: Callable[[Span], T],
        *,
        query: Query | None = None,
    ) -> T:
        return operation(Span(None))


class IngestTrace(Span):
    def __init__(
        self,
        context: ExecutionContext,
        dispatcher: EventDispatcher | None,
        fingerprint: str,
        stage: str = "ingest",
        progress: IngestProgress | None = None,
    ):
        execution = (
            _Execution(
                context, dispatcher, Tracer(config_fingerprint=fingerprint), None
            )
            if dispatcher
            else None
        )
        super().__init__(execution, uuid4().hex)
        self.context = context
        self.progress = progress
        self._stage = stage
        self._start = time.monotonic()
        self.record("start")

    def record(self, kind: str, error: ContractError | None = None) -> None:
        if self._execution and self._id:
            with self._execution.observe():
                elapsed = (time.monotonic() - self._start) * 1000
                self._execution.emit(
                    self._id,
                    None,
                    self._stage,
                    kind,
                    elapsed,
                    error,
                    ingest=self.progress,
                )
