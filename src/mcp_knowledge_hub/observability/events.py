import logging
from asyncio import CancelledError
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

from ..contracts import ContractError, Trace, TraceEvent
from .redaction import identifier, safe_event


class JsonlWriter:
    def __init__(self, path: Path):
        self._path = path

    def __call__(self, event: TraceEvent) -> None:
        with self._path.open("a", encoding="utf-8") as stream:
            stream.write(safe_event(event).model_dump_json(exclude_none=True) + "\n")

    def read(self, keys: set[str]) -> Iterator[TraceEvent]:
        try:
            with self._path.open("rb") as stream:
                for line in stream:
                    try:
                        event = TraceEvent.model_validate_json(line)
                    except ValueError:
                        continue
                    if event.trace_id in keys:
                        yield safe_event(event)
        except FileNotFoundError:
            pass


Subscriber = Callable[[TraceEvent], None]


class EventDispatcher:
    def __init__(self, writer: Subscriber, subscribers: tuple[Subscriber, ...] = ()):
        self._writer = writer
        self._subscribers = subscribers
        self._lock = Lock()
        self.failure_count = 0

    def report_failure(self, source: str) -> None:
        with self._lock:
            self.failure_count += 1
        try:
            logging.getLogger(__name__).warning("trace %s failed", source)
        except (Exception, CancelledError):
            pass

    def record_publication(self, trace_ids: set[str]) -> None:
        self._append_outcome(trace_ids, "ingest", "published", None)

    def record_delivery_failure(self, error: ContractError) -> None:
        self._append_outcome({error.trace_id}, "root", "failed", error)

    def _append_outcome(
        self, trace_ids: set[str], stage: str, kind: str, error: ContractError | None
    ) -> None:
        if not trace_ids or not isinstance(self._writer, JsonlWriter):
            return
        try:
            roots: dict[str, TraceEvent] = {}
            last: dict[str, int] = {}
            for event in self._writer.read(trace_ids):
                last[event.trace_id] = event.seq
                if event.parent_span_id is None and event.stage == stage:
                    roots[event.trace_id] = event
            for root in roots.values():
                self.publish(
                    root.model_copy(
                        update={
                            "kind": kind,
                            "event_id": uuid4().hex,
                            "seq": last[root.trace_id] + 1,
                            "timestamp": datetime.now(UTC),
                            "duration_ms": None,
                            "error": error,
                        }
                    )
                )
        except Exception:
            self.report_failure("outcome")

    def publish(self, event: TraceEvent) -> bool:
        event = safe_event(event)
        for subscriber in self._subscribers:
            try:
                subscriber(event)
            except (Exception, CancelledError):
                self.report_failure("subscriber")
                event = event.model_copy(update={"incomplete": True})
        try:
            self._writer(event)
        except (Exception, CancelledError):
            self.report_failure("writer")
            return False
        return not event.incomplete


def _event_path(workspace: str) -> Path:
    return Path(workspace) / "events.jsonl"


def local_dispatcher(
    workspace: str, subscribers: tuple[Subscriber, ...]
) -> EventDispatcher:
    return EventDispatcher(JsonlWriter(_event_path(workspace)), subscribers)


def read_trace(workspace: str, trace_id: str) -> Trace:
    key = identifier(trace_id)
    events = list(JsonlWriter(_event_path(workspace)).read({key}))
    events.sort(key=lambda e: e.seq)
    if not events:
        return Trace(trace_id=key, status="not_found")
    start, end = events[0], events[-1]
    complete = (
        start.kind == "start"
        and start.parent_span_id is None
        and end.parent_span_id is None
        and end.span_id == start.span_id
        and end.stage == start.stage
        and end.kind
        in {
            "success",
            "degraded",
            "failed",
            "timeout",
            "cancelled",
            "published",
            "skipped",
        }
        and all(e.seq == i and not e.incomplete for i, e in enumerate(events, 1))
    )
    return Trace(
        trace_id=key,
        events=tuple(events),
        status=end.kind if complete else "incomplete",
    )
