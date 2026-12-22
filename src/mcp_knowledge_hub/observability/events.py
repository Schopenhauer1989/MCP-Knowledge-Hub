import logging
from asyncio import CancelledError
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

from ..contracts import ContractError, Trace, TraceEvent
from ..contracts.execution import AgentReason, AnswerProgress
from .history import TraceHistory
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
        self._append_outcome(
            {error.trace_id},
            "agent" if error.stage == "agent" else "root",
            "failed",
            error,
        )

    def _append_outcome(
        self, trace_ids: set[str], stage: str, kind: str, error: ContractError | None
    ) -> None:
        if not trace_ids or not isinstance(self._writer, (JsonlWriter, TraceHistory)):
            return
        try:
            roots: dict[str, TraceEvent] = {}
            last: dict[str, int] = {}
            for event in self._writer.read(trace_ids):
                last[event.trace_id] = event.seq
                if event.parent_span_id is None and event.stage == stage:
                    roots[event.trace_id] = event
            for root in roots.values():
                progress = root.ingest
                if progress and kind == "published":
                    progress = progress.model_copy(update={"status": "published"})
                agent = root.agent
                if error and agent:
                    agent = agent.model_copy(
                        update={
                            "status": "error",
                            "reason": AgentReason(error.code),
                            "citations": (),
                        }
                    )
                self.publish(
                    root.model_copy(
                        update={
                            "kind": kind,
                            "ingest": progress,
                            "agent": agent,
                            "answer": AnswerProgress(status="error")
                            if error and root.answer
                            else root.answer,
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


def local_dispatcher(
    workspace: str, subscribers: tuple[Subscriber, ...], *, jsonl: bool = False
) -> EventDispatcher:
    log = JsonlWriter(Path(workspace) / "events.jsonl") if jsonl else None
    return EventDispatcher(TraceHistory(workspace, log=log), subscribers)


def read_trace(workspace: str, trace_id: str) -> Trace:
    records = TraceHistory(workspace).query(trace_id=trace_id)
    return (
        records[0]
        if records
        else Trace(trace_id=identifier(trace_id), status="not_found")
    )
