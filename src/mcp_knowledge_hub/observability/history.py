import json
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Set
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

import portalocker

from ..contracts import Trace, TraceEvent
from ..infrastructure.manifest import pending_trace_cleanup
from .redaction import identifier, safe_event

_TERMINAL = {
    "success",
    "degraded",
    "failed",
    "timeout",
    "cancelled",
    "published",
    "partial",
    "skipped",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL, seq INTEGER NOT NULL,
    stage TEXT NOT NULL, incomplete INTEGER NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS execution ON events(trace_id, seq);
CREATE INDEX IF NOT EXISTS component ON events(stage, trace_id);
CREATE TABLE IF NOT EXISTS traces (
    trace_id TEXT PRIMARY KEY, run_id TEXT, started TEXT NOT NULL, status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS timeline ON traces(started DESC, trace_id);
CREATE INDEX IF NOT EXISTS batch ON traces(run_id);
CREATE INDEX IF NOT EXISTS outcome ON traces(status);
"""


def _utc(timestamp: datetime) -> str:
    if timestamp.utcoffset() is None:
        raise ValueError("Expected a timezone-aware timestamp")
    return timestamp.astimezone(UTC).isoformat(timespec="microseconds")


def _index(db: sqlite3.Connection, key: str) -> None:
    first, last, count, distinct, broken = db.execute(
        """SELECT min(seq), max(seq), count(*), count(DISTINCT seq), max(incomplete)
           FROM events WHERE trace_id = ?""",
        (key,),
    ).fetchone()
    ends = [
        TraceEvent.model_validate_json(payload)
        for (payload,) in db.execute(
            "SELECT payload FROM events WHERE trace_id = ? AND seq IN (?, ?) ORDER BY seq",
            (key, first, last),
        )
    ]
    start, end = ends[0], ends[-1]
    complete = (
        first == 1
        and last == count == distinct
        and not broken
        and start.kind == "start"
        and start.parent_span_id is None
        and end.parent_span_id is None
        and end.span_id == start.span_id
        and end.stage == start.stage
        and end.kind in _TERMINAL
    )
    db.execute(
        "INSERT OR REPLACE INTO traces VALUES (?, ?, ?, ?)",
        (
            key,
            start.run_id,
            _utc(start.timestamp),
            end.kind if complete else "incomplete",
        ),
    )


def _insert(db: sqlite3.Connection, event: TraceEvent) -> bool:
    inserted = db.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(event_id) DO NOTHING",
        (
            event.event_id,
            event.trace_id,
            event.seq,
            event.stage,
            event.incomplete,
            event.model_dump_json(exclude_none=True),
        ),
    )
    return bool(inserted.rowcount)


def _log_events(path: Path) -> Iterator[TraceEvent]:
    if path.is_file():
        with path.open("rb") as stream:
            for line in stream:
                try:
                    yield safe_event(TraceEvent.model_validate_json(line))
                except ValueError:
                    continue


class TraceHistory:
    def __init__(
        self, workspace: str | Path, *, log: Callable[[TraceEvent], None] | None = None
    ):
        self._log = log
        self._path = Path(workspace) / "traces.sqlite3"
        self._log_path = Path(workspace) / "events.jsonl"

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path)) as db:
            if not db.execute("PRAGMA user_version").fetchone()[0]:
                db.executescript(_SCHEMA)
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    if not db.execute("PRAGMA user_version").fetchone()[0]:
                        keys = {
                            event.trace_id
                            for event in _log_events(self._log_path)
                            if _insert(db, event)
                        }
                        for key in keys:
                            _index(db, key)
                        db.execute("PRAGMA user_version = 1")
            with db:
                yield db

    def __call__(self, event: TraceEvent) -> None:
        event = safe_event(event)
        with self._writer():
            with self._connect() as db:
                if not _insert(db, event):
                    return
                _index(db, event.trace_id)
            if self._log:
                try:
                    self._log(event)
                except OSError:
                    with self._connect() as db:
                        db.execute(
                            "UPDATE events SET incomplete=1, payload=? WHERE event_id=?",
                            (
                                event.model_copy(
                                    update={"incomplete": True}
                                ).model_dump_json(exclude_none=True),
                                event.event_id,
                            ),
                        )
                        _index(db, event.trace_id)
                    raise

    @contextmanager
    def _writer(self) -> Iterator[None]:
        try:
            with portalocker.Lock(
                self._path.with_suffix(".lock"),
                mode="a+b",
                timeout=5,
                check_interval=0.01,
            ):
                yield
        except portalocker.LockException:
            raise BlockingIOError("trace history is busy") from None

    def summary(self) -> tuple[dict[str, int], dict[str, int]]:
        if not self._path.is_file() and not self._log_path.is_file():
            return {}, {}
        with self._connect() as db:
            db.execute("BEGIN")
            counts = Counter()
            for status, total in db.execute(
                "SELECT status,count(*) FROM traces GROUP BY status"
            ):
                counts[status if status in _TERMINAL else "incomplete"] += total
            errors = Counter()
            for (payload,) in db.execute(
                "SELECT payload FROM events WHERE json_extract(payload,'$.error') IS NOT NULL"
            ):
                error = safe_event(TraceEvent.model_validate_json(payload)).error
                if error:
                    errors[error.code] += 1
            return dict(counts), dict(errors)

    def query(
        self,
        *,
        run_id: str | None = None,
        trace_id: str | None = None,
        status: str | None = None,
        component: str | None = None,
        since: datetime | None = None,
        before: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Trace]:
        if limit <= 0 or offset < 0:
            raise ValueError("Expected positive limit and non-negative offset")
        filters: dict[str, str] = {}
        if trace_id is not None:
            filters["trace_id = ?"] = identifier(trace_id)
        if run_id is not None:
            filters["run_id = ?"] = identifier(run_id)
        if status is not None:
            filters["status = ?"] = status
        if component is not None:
            filters["trace_id IN (SELECT trace_id FROM events WHERE stage = ?)"] = (
                identifier(component)
            )
        if since is not None:
            filters["started >= ?"] = _utc(since)
        if before is not None:
            filters["started < ?"] = _utc(before)
        where = " AND ".join(filters) or "1"
        with self._connect() as db:
            db.execute("BEGIN")
            return [
                Trace(
                    trace_id=key,
                    run_id=run,
                    status=outcome,
                    events=tuple(
                        safe_event(TraceEvent.model_validate_json(payload))
                        for (payload,) in db.execute(
                            "SELECT payload FROM events WHERE trace_id = ? ORDER BY seq, event_id",
                            (key,),
                        )
                    ),
                )
                for key, run, outcome in db.execute(
                    f"SELECT trace_id,run_id,status FROM traces WHERE {where} ORDER BY started DESC, trace_id LIMIT ? OFFSET ?",
                    (*filters.values(), limit, offset),
                )
            ]

    def read(self, keys: set[str]) -> Iterator[TraceEvent]:
        for key in keys:
            for trace in self.query(trace_id=key):
                yield from trace.events

    def export_jsonl(self, path: Path, *, trace_id: str | None = None) -> int:
        key = identifier(trace_id) if trace_id is not None else None
        count = 0
        with self._connect() as db, path.open("x", encoding="utf-8") as stream:
            for (payload,) in db.execute(
                """SELECT payload FROM events WHERE ? IS NULL OR trace_id = ?
                   ORDER BY trace_id, seq, event_id""",
                (key, key),
            ):
                event = safe_event(TraceEvent.model_validate_json(payload))
                stream.write(event.model_dump_json(exclude_none=True) + "\n")
                count += 1
        return count

    def cleanup(self, *, retention_days: int, now: datetime | None = None) -> int:
        if retention_days < 1:
            raise ValueError("Expected positive retention days")
        cutoff = _utc((now or datetime.now(UTC)) - timedelta(days=retention_days))
        with (
            self._writer(),
            pending_trace_cleanup(self._path.parent) as pending,
            self._connect() as db,
        ):
            db.execute("BEGIN IMMEDIATE")
            self._forget(db, pending)
            db.execute(
                "DELETE FROM events WHERE trace_id IN (SELECT trace_id FROM traces WHERE started < ?)",
                (cutoff,),
            )
            deleted = db.execute(
                "DELETE FROM traces WHERE started < ?", (cutoff,)
            ).rowcount
            db.commit()
            self._refresh_log(db)
            return deleted

    def forget_documents(self, document_ids: Set[str] | Mapping[str, str]) -> None:
        if not document_ids or not (self._path.exists() or self._log_path.is_file()):
            return
        with self._writer(), self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            pending = (
                document_ids
                if isinstance(document_ids, Mapping)
                else dict.fromkeys(document_ids)
            )
            self._forget(db, pending)
            db.commit()
            self._refresh_log(db)

    @staticmethod
    def _forget(db: sqlite3.Connection, pending: Mapping[str, str | None]) -> None:
        if not pending:
            return
        db.execute(
            """UPDATE events SET payload = json_remove(payload, '$.ingest', '$.query_length',
               '$.source_ranges', '$.metrics', '$.display_schema', '$.snapshot_id')
               WHERE trace_id IN (
                    SELECT trace_id FROM events JOIN traces USING(trace_id)
                    JOIN json_each(?) AS removed ON removed.key=json_extract(payload, '$.ingest.document_id')
                    WHERE removed.value IS NULL OR started<=removed.value
               )""",
            (json.dumps(dict(pending)),),
        )

    def _refresh_log(self, db: sqlite3.Connection) -> None:
        path = self._log_path
        if not path.is_file():
            return
        with NamedTemporaryFile(
            dir=path.parent, mode="w", encoding="utf-8", delete_on_close=False
        ) as out:
            for event in _log_events(path):
                row = db.execute(
                    "SELECT payload FROM events WHERE event_id=?", (event.event_id,)
                ).fetchone()
                if row:
                    event = safe_event(TraceEvent.model_validate_json(row[0]))
                    out.write(event.model_dump_json(exclude_none=True) + "\n")
            out.close()
            Path(out.name).replace(path)
