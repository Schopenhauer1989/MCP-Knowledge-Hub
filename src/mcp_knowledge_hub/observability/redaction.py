import re
from collections.abc import Mapping
from hashlib import sha256

from ..contracts import ContractError, TraceEvent
from ..contracts.base import FrozenJson
from ..contracts.execution import RERANK_ERRORS, EvidenceReference

_CREDENTIAL_LABEL = r"authorization|bearer|api[-_ ]?key|secret|password|token"
_KEY_PREFIX = r"(?<![a-z0-9])(?:sk[-_]|gh[pousr]_|xox[a-z]-|eyJ)"
_CREDENTIAL = re.compile(rf"{_CREDENTIAL_LABEL}|{_KEY_PREFIX}", re.IGNORECASE)
_CREDENTIAL_VALUE = re.compile(
    rf"{_KEY_PREFIX}|bearer\s+\S|(?:{_CREDENTIAL_LABEL})[\s'\"]*[:=_-]\s*\S",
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


def redact_credentials(text: str) -> str:
    return "[redacted]" if _CREDENTIAL.search(text) else text


def redact_credential_values(text: str) -> str:
    return "[redacted]" if _CREDENTIAL_VALUE.search(text) else text


def query_preview(text: str) -> str | None:
    if _CREDENTIAL.search(text) or re.search(
        r"[^\w ，。！？、]|[a-zA-Z0-9_]{12}", text
    ):
        return None
    return text


def _display_schema(
    event: TraceEvent, metrics: Mapping[str, object]
) -> dict[str, FrozenJson] | None:
    schema = event.display_schema
    if not schema or not metrics:
        return None
    fields = schema.get("properties", schema.get("display"))
    properties: dict[str, FrozenJson] = {}
    if isinstance(fields, Mapping):
        for key in metrics:
            field = fields.get(key)
            if not isinstance(field, Mapping):
                continue
            hints: dict[str, FrozenJson] = {}
            for name in ("label", "unit"):
                value = field.get(name)
                if (
                    isinstance(value, str)
                    and re.fullmatch(r"[\w %./-]{1,32}", value)
                    and not _CREDENTIAL.search(value)
                ):
                    hints[name] = value
            if field.get("type") in ("integer", "number", "boolean"):
                hints["type"] = field["type"]
            if field.get("display") == "percentage":
                hints["display"] = "percentage"
            if hints:
                properties[key] = hints
    result: dict[str, FrozenJson] = {"properties": properties}
    version = schema.get("schema_version")
    if isinstance(version, str):
        result["schema_version"] = safe_version(version)
    return result


def _reference(ref: EvidenceReference) -> EvidenceReference:
    return ref.model_copy(
        update={
            "source_ranges": tuple(
                span.model_copy(update={"block_id": identifier(span.block_id)})
                for span in ref.source_ranges
            )
        }
    )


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
    context = event.context
    if context:
        hits = tuple(
            hit.model_copy(update={"reference": _reference(hit.reference)})
            if hit.reference
            else hit
            for hit in context.hits
        )
        context = context.model_copy(update={"hits": hits})
    rerank = event.rerank
    if rerank:
        hits = tuple(
            hit.model_copy(update={"chunk_id": identifier(hit.chunk_id)})
            for hit in rerank.hits
        )
        rerank = rerank.model_copy(update={"hits": hits})
    metrics = {
        k: v
        for k, v in (event.metrics or {}).items()
        if identifier(k) == k or k == "token_count"
    }
    return TraceEvent(
        pipeline_trace_id=identifier(event.pipeline_trace_id)
        if event.pipeline_trace_id
        else None,
        parent_run_id=identifier(event.parent_run_id) if event.parent_run_id else None,
        attempt=event.attempt,
        variant_id=identifier(event.variant_id) if event.variant_id else None,
        metrics=metrics or None,
        display_schema=_display_schema(event, metrics),
        filter_sources=event.filter_sources,
        dense=event.dense,
        bm25=event.bm25,
        fusion=event.fusion,
        context=context,
        rerank=rerank,
        ingest=event.ingest,
        agent=event.agent,
        answer=event.answer,
        config_fingerprint=event.config_fingerprint,
        component_id=identifier(event.component_id) if event.component_id else None,
        top_k=event.top_k,
        references={key: _reference(ref) for key, ref in event.references.items()}
        if event.references is not None
        else None,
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
            r.model_copy(update={"block_id": identifier(r.block_id)})
            for r in event.source_ranges
        ),
    )
