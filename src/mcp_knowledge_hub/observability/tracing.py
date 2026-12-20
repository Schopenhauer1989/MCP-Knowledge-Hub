from __future__ import annotations

import time
from asyncio import CancelledError as AsyncCancelledError
from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import TypeVar
from uuid import uuid4

from ..contracts import ContractError, ExecutionContext, Query, SourceRange, TraceEvent
from .debug import LocalDebug
from .events import EventDispatcher
from .redaction import identifier

T = TypeVar("T")


_ERRORS = {
    "failed": ("STAGE_FAILED", "stage execution failed"),
    "cancelled": ("CANCELLED", "execution cancelled"),
    "timeout": ("TIMEOUT", "execution timed out"),
}


class _Execution:
    def __init__(
        self,
        context: ExecutionContext,
        dispatcher: EventDispatcher,
        tracer: Tracer,
        query: Query | None,
    ):
        self.query_length = len(query.text) if query else None
        self.tracer = tracer
        self.lock = Lock()
        self.trace_id = identifier(context.trace_id)
        self.run_id = identifier(context.run_id) if context.run_id else None
        self.snapshot_id = (
            identifier(context.snapshot_id) if context.snapshot_id else None
        )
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
            except (Exception, AsyncCancelledError):
                self.incomplete = True
                self.dispatcher.report_failure("tracer")

    def emit(
        self,
        span_id: str,
        parent: str | None,
        stage: str,
        kind: str,
        duration: float | None = None,
        source_ranges: tuple[SourceRange, ...] = (),
    ) -> None:
        stage = identifier(stage)
        source_ranges = tuple(
            SourceRange(block_id=identifier(r.block_id), start=r.start, end=r.end)
            for r in source_ranges
        )
        error = None
        if kind in _ERRORS:
            code, message = _ERRORS[kind]
            error = ContractError(
                trace_id=self.trace_id,
                stage=stage,
                code=code,
                safe_message=message,
                retryable=False,
            )
        self.seq += 1
        self.incomplete = not self.dispatcher.publish(
            TraceEvent(
                incomplete=self.incomplete,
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
                timestamp=self.tracer.utc_now(),
                error=error,
            )
        )


class Span:
    def __init__(self, execution: _Execution | None, span_id: str | None = None):
        self._execution = execution
        self._id = span_id

    def run(
        self,
        stage: str,
        operation: Callable[[Span], T],
        *,
        source_ranges: tuple[SourceRange, ...] = (),
    ) -> T:
        if self._execution is None:
            return operation(self)
        child_id = None
        with self._execution.observe():
            started = self._execution.tracer.monotonic()
            child_id = uuid4().hex
            self._execution.emit(
                child_id, self._id, stage, "start", source_ranges=source_ranges
            )
        if child_id is None:
            return operation(Span(None))
        kind = "failed"
        try:
            result = operation(Span(self._execution, child_id))
            if isinstance(result, ContractError):
                kind = {"CANCELLED": "cancelled", "TIMEOUT": "timeout"}.get(
                    result.code, "failed"
                )
            else:
                kind = "success"
            return result
        except (AsyncCancelledError, CancelledError):
            kind = "cancelled"
            raise
        except TimeoutError:
            kind = "timeout"
            raise
        finally:
            with self._execution.observe():
                duration = (self._execution.tracer.monotonic() - started) * 1000
                self._execution.emit(child_id, self._id, stage, kind, duration)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Tracer:
    utc_now: Callable[[], datetime] = _utc_now
    monotonic: Callable[[], float] = time.monotonic
    debug: LocalDebug | None = None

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
