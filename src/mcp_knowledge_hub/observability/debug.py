import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from threading import Lock

from ..contracts import Query
from .redaction import identifier, query_preview


@dataclass(frozen=True)
class QueryDetail:
    query_bytes: int
    query_text: str | None = field(repr=False)


class LocalDebug:
    def __init__(
        self,
        *,
        ttl: timedelta,
        allow_query_text: bool = False,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self._clock = monotonic
        self._expires = self._clock() + ttl.total_seconds()
        self._authorized = allow_query_text is True
        self._queries: dict[str, QueryDetail] = {}
        self._lock = Lock()

    def _active(self) -> bool:
        if self._clock() >= self._expires:
            self._queries.clear()
            return False
        return True

    def capture(self, trace_id: str, query: Query) -> None:
        with self._lock:
            if self._active():
                self._queries[identifier(trace_id)] = QueryDetail(
                    len(query.text.encode()),
                    query_preview(query.text) if self._authorized else None,
                )

    def get(self, trace_id: str) -> QueryDetail | None:
        with self._lock:
            return self._queries.get(identifier(trace_id)) if self._active() else None
