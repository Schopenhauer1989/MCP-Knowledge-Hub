from datetime import datetime, timezone

from mcp_knowledge_hub.contracts import (
    ContractError,
    ExecutionContext,
    Trace,
    TraceEvent,
)


def test_failed_trace_keeps_event_identity_and_safe_error():
    error = ContractError(
        code="TIMEOUT",
        stage="dense",
        retryable=True,
        safe_message="检索超时",
        trace_id="t1",
    )
    event = TraceEvent(
        trace_id="t1",
        event_id="e1",
        seq=1,
        span_id="s2",
        parent_span_id="s1",
        stage="dense",
        kind="timeout",
        timestamp=datetime(2026, 1, 2, tzinfo=timezone.utc),
        duration_ms=11.5,
        error=error,
    )
    trace = Trace(trace_id="t1", run_id="r1", status="failed", events=(event,))
    restored = Trace.model_validate_json(trace.model_dump_json(), strict=True)
    assert restored == trace
    assert restored.events[0].error == error
    assert error.model_dump() == {
        "code": "TIMEOUT",
        "stage": "dense",
        "retryable": True,
        "safe_message": "检索超时",
        "trace_id": "t1",
    }


def test_execution_context_shares_cancellation_only_within_one_execution():
    context = ExecutionContext(trace_id="t1", run_id="r1", snapshot_id="s1")
    signal = context.cancellation
    assert not signal.is_set()
    context.cancellation.set()
    assert signal.is_set()
    assert context.model_dump() == {
        "trace_id": "t1",
        "run_id": "r1",
        "snapshot_id": "s1",
    }
    restored = ExecutionContext.model_validate_json(context.model_dump_json())
    assert restored.model_dump() == context.model_dump()
    assert not restored.cancellation.is_set()
