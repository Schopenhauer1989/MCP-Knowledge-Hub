import logging
from asyncio import CancelledError
from collections.abc import Callable
from pathlib import Path
from threading import Lock

from ..contracts import TraceEvent
from .redaction import safe_event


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
