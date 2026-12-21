from __future__ import annotations

import asyncio
import concurrent.futures
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from statistics import median
from threading import Lock
from typing import TypeVar
from uuid import uuid4

from ..contracts import (
    Candidate,
    ContractError,
    ExecutionContext,
    Query,
    SourceRange,
    TraceEvent,
)
from ..contracts.execution import DenseHit, DenseProgress, IngestProgress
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
        dense: DenseProgress | None = None,
        ingest: IngestProgress | None = None,
    ) -> None:
        self.seq += 1
        self.incomplete = not self.dispatcher.publish(
            TraceEvent(
                dense=dense,
                ingest=ingest,
                incomplete=self.incomplete,
                config_fingerprint=self.config_fingerprint,
                component_version=component_version,
                run_id=self.run_id,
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
                timestamp=self.utc_now(),
            )
        )


class Span:
    def __init__(self, execution: _Execution | None, span_id: str | None = None):
        self._execution = execution
        self._id = span_id
        self._dense: DenseProgress | None = None

    def record_dense(self, candidates: tuple[Candidate, ...]) -> None:
        if self._execution is None:
            return
        with self._execution.observe():
            hits = tuple(
                DenseHit(
                    chunk_id=c.chunk_id,
                    rank=c.route_ranks["dense"],
                    score=c.scores["dense"],
                )
                for c in candidates
            )
            scores = [hit.score for hit in hits]
            self._dense = DenseProgress(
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
    ) -> T:
        if self._execution is None:
            return operation(self)
        child_id = None
        with self._execution.observe():
            started = self._execution.monotonic()
            child_id = uuid4().hex
            self._execution.emit(
                child_id,
                self._id,
                stage,
                "start",
                source_ranges=source_ranges,
                component_version=component_version,
            )
        if child_id is None:
            return operation(Span(None))
        kind = "failed"
        error = None
        child = Span(self._execution, child_id)
        try:
            result = operation(child)
            if isinstance(result, ContractError):
                error = result
                kind = ERROR_KINDS.get(result.code, "failed")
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
                    dense=child._dense,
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
