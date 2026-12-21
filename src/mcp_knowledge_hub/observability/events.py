import logging
from asyncio import CancelledError
from collections.abc import Callable
from pathlib import Path
from threading import Lock

from ..contracts import Trace, TraceEvent
from .redaction import identifier, safe_event


class JsonlWriter:
    def __init__(self, path: Path):
        self._path = path

    def __call__(self, event: TraceEvent) -> None:
        with self._path.open("a", encoding="utf-8") as stream:
            stream.write(safe_event(event).model_dump_json(exclude_none=True) + "\n")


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
    events = []
    try:
        with _event_path(workspace).open("rb") as stream:
            for line in stream:
                try:
                    event = TraceEvent.model_validate_json(line)
                except ValueError:
                    continue
                if event.trace_id == key:
                    events.append(safe_event(event))
    except FileNotFoundError:
        pass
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
