import re
from hashlib import sha256

from ..contracts import ContractError, SourceRange, TraceEvent
from ..contracts.execution import RERANK_ERRORS

_CREDENTIAL = re.compile(
    r"authorization|bearer|api[-_ ]?key|secret|password|token|^sk[-_]|^gh[pousr]_|^xox[a-z]-|^eyJ",
    re.IGNORECASE,
)
_ERRORS = {
    "failed": ("STAGE_FAILED", "stage execution failed"),
    "cancelled": ("CANCELLED", "execution cancelled"),
    "timeout": ("TIMEOUT", "execution timed out"),
}
ERROR_KINDS = {code: kind for kind, (code, _) in _ERRORS.items()}


def identifier(value: str) -> str:
    if re.fullmatch(
        r"[A-Za-z0-9_-]{1,64}(?::[0-9]{1,16})?", value
    ) and not _CREDENTIAL.search(value):
        return value
    return "redacted-" + sha256(value.encode("utf-8", "replace")).hexdigest()[:24]


def safe_version(value: str) -> str:
    if len(value) <= 64 and re.fullmatch(
        r"v?[0-9]+(?:[.][0-9]+)*(?:[-.]?(?:a|b|alpha|beta|rc|dev|post)[.-]?[0-9]+)*",
        value,
        re.IGNORECASE,
    ):
        return value
    return identifier(value)


def query_preview(text: str) -> str | None:
    if _CREDENTIAL.search(text) or re.search(
        r"[^\w ，。！？、]|[a-zA-Z0-9_]{12}", text
    ):
        return None
    return text


def safe_event(event: TraceEvent) -> TraceEvent:
    trace_id = identifier(event.trace_id)
    stage = identifier(event.stage)
    kind = identifier(event.kind)
    error = None
    if event.error or kind in _ERRORS:
        code, message = _ERRORS.get(kind, _ERRORS["failed"])
        if stage == "rerank" and event.error and event.error.code in RERANK_ERRORS:
            code = event.error.code
            message = RERANK_ERRORS[code]
        error = ContractError(
            trace_id=trace_id,
            stage=stage,
            code=code,
            safe_message=message,
            retryable=event.error.retryable if event.error else False,
        )
    rerank = event.rerank
    if rerank:
        hits = tuple(
            hit.model_copy(update={"chunk_id": identifier(hit.chunk_id)})
            for hit in rerank.hits
        )
        rerank = rerank.model_copy(update={"hits": hits})
    return TraceEvent(
        filter_sources=event.filter_sources,
        dense=event.dense,
        bm25=event.bm25,
        fusion=event.fusion,
        context=event.context,
        rerank=rerank,
        ingest=event.ingest,
        config_fingerprint=event.config_fingerprint,
        component_version=safe_version(event.component_version)
        if event.component_version
        else None,
        trace_id=trace_id,
        run_id=identifier(event.run_id) if event.run_id else None,
        snapshot_id=identifier(event.snapshot_id) if event.snapshot_id else None,
        event_id=identifier(event.event_id),
        seq=event.seq,
        span_id=identifier(event.span_id),
        parent_span_id=identifier(event.parent_span_id)
        if event.parent_span_id
        else None,
        stage=stage,
        kind=kind,
        timestamp=event.timestamp,
        duration_ms=event.duration_ms,
        error=error,
        incomplete=event.incomplete,
        query_length=event.query_length,
        source_ranges=tuple(
            SourceRange(block_id=identifier(r.block_id), start=r.start, end=r.end)
            for r in event.source_ranges
        ),
    )
