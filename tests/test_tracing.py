import asyncio
import concurrent.futures
from asyncio import CancelledError
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest

from mcp_knowledge_hub.contracts import (
    ContractError,
    ExecutionContext,
    Query,
    SourceRange,
    StageData,
    TraceEvent,
)
from mcp_knowledge_hub.observability import (
    EventDispatcher,
    JsonlWriter,
    LocalDebug,
    NoOpTracer,
    Span,
    Tracer,
    trace_key,
)
from tests.redaction import SENTINEL, assert_redacted


def read_events(path: Path, trace_id: str) -> list[TraceEvent]:
    records = (
        TraceEvent.model_validate_json(line, strict=True)
        for line in path.read_text(encoding="utf-8").splitlines()
    )
    return [event for event in records if event.trace_id == trace_key(trace_id)]


def fixed_operation(
    tracer: Tracer | NoOpTracer,
    dispatcher: EventDispatcher,
    context: ExecutionContext,
    outcome: str = "success",
):
    def transform(span: Span):
        if outcome == "failed":
            return ContractError(
                code="STAGE_FAILED",
                stage="transform",
                trace_id=context.trace_id,
                retryable=False,
                safe_message="stage execution failed",
            )
        if outcome == "cancelled":
            context.cancellation.set()
            raise CancelledError()
        if outcome == "timeout":
            raise TimeoutError()
        return StageData(fields={"text": "abc!"})

    return tracer.trace(
        context, dispatcher, lambda root: root.run("transform", transform)
    )


def assert_paired(events: list[TraceEvent]):
    root, stage, stage_end, root_end = events
    assert root.span_id == root_end.span_id != stage.span_id == stage_end.span_id
    assert root.parent_span_id is root_end.parent_span_id is None
    assert stage.parent_span_id == stage_end.parent_span_id == root.span_id
    assert root.kind == stage.kind == "start"


def test_local_events_pair_root_and_stage_by_trace_id(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    dispatcher = EventDispatcher(JsonlWriter(path))
    tracer = Tracer()
    for trace_id in ("first", "second"):
        result = fixed_operation(
            tracer, dispatcher, ExecutionContext(trace_id=trace_id)
        )
        assert result == StageData(fields={"text": "abc!"})

    events = read_events(path, "first")
    assert [(e.stage, e.kind, e.seq) for e in events] == [
        ("root", "start", 1),
        ("transform", "start", 2),
        ("transform", "success", 3),
        ("root", "success", 4),
    ]
    assert_paired(events)
    assert all(e.error is None for e in events)
    other = read_events(path, "second")
    assert [e.seq for e in other] == [1, 2, 3, 4]
    assert len({e.event_id for e in events + other}) == 8


@pytest.mark.parametrize(
    ("outcome", "code"),
    [("failed", "STAGE_FAILED"), ("cancelled", "CANCELLED"), ("timeout", "TIMEOUT")],
)
def test_terminal_error_on_stage_and_root(tmp_path: Path, outcome: str, code: str):
    path = tmp_path / "events.jsonl"
    context = ExecutionContext(trace_id="t")
    dispatcher = EventDispatcher(JsonlWriter(path))
    if outcome == "failed":
        result = fixed_operation(Tracer(), dispatcher, context, outcome)
        assert isinstance(result, ContractError) and result.code == code
    else:
        with pytest.raises(CancelledError if outcome == "cancelled" else TimeoutError):
            fixed_operation(Tracer(), dispatcher, context, outcome)
    assert context.cancellation.is_set() == (outcome == "cancelled")
    events = read_events(path, "t")
    assert_paired(events)
    for event in events[2:]:
        assert event.kind == outcome
        assert event.error and event.error.safe_message
        assert event.error.trace_id == "t" and event.error.code == code


def test_parallel_spans_use_elapsed_time_even_if_utc_moves_back(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    elapsed = 0

    def advance():
        nonlocal elapsed
        elapsed = 2

    barrier = Barrier(2, action=advance, timeout=5)

    def branch(span: Span):
        barrier.wait()
        return StageData(fields={"hits": 1})

    def parallel(root: Span):
        with ThreadPoolExecutor(2) as pool:
            futures = [
                pool.submit(root.run, name, branch) for name in ("dense", "sparse")
            ]
            return [f.result() for f in futures]

    tracer = Tracer(
        utc_now=lambda: start - timedelta(seconds=elapsed), monotonic=lambda: elapsed
    )
    results = tracer.trace(
        ExecutionContext(trace_id="t"), EventDispatcher(JsonlWriter(path)), parallel
    )
    assert results == [StageData(fields={"hits": 1})] * 2
    events = read_events(path, "t")
    assert [e.seq for e in events] == list(range(1, 7))
    root, *branches, end = events
    assert {e.parent_span_id for e in branches} == {root.span_id}
    assert {e.stage for e in branches} == {"dense", "sparse"}
    assert {e.span_id for e in branches[:2]} == {e.span_id for e in branches[2:]}
    assert all(e.timestamp.utcoffset() == timedelta(0) for e in events)
    assert root.timestamp == start > end.timestamp
    assert [e.duration_ms for e in events] == [None, None, None, 2000, 2000, 2000]


@pytest.mark.parametrize("outcome", ["success", "failed", "cancelled", "timeout"])
def test_collection_faults_leave_business_outcome_unchanged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, outcome: str
):
    def broken(event: TraceEvent):
        raise CancelledError(SENTINEL)

    def execute(mode: str):
        context = ExecutionContext(trace_id="t")
        path = tmp_path / mode
        write = JsonlWriter(path)

        def intermittent(event: TraceEvent):
            if event.seq == 2:
                raise OSError(SENTINEL)
            write(event)

        subscribers = (broken,) if mode == "subscriber" else ()
        dispatcher = EventDispatcher(
            intermittent if mode == "writer" else write, subscribers
        )
        tracer = NoOpTracer() if mode == "off" else Tracer()
        caplog.clear()
        try:
            result = fixed_operation(tracer, dispatcher, context, outcome)
        except (CancelledError, TimeoutError) as exc:
            result = (type(exc), exc.args)
        faults = {"subscriber": 4, "writer": 1}.get(mode, 0)
        assert dispatcher.failure_count == faults
        assert len(caplog.records) == faults
        if faults:
            assert all(
                mode in r.message and r.levelname == "WARNING" for r in caplog.records
            )
        if mode == "off":
            assert not path.exists()
        else:
            events = read_events(path, "t")
            assert len(events) == (3 if mode == "writer" else 4)
            assert events[-1].incomplete == bool(faults)
            assert events[-1].kind == outcome
            assert_redacted(path.read_text())
        assert_redacted(result, caplog.text)
        return result, context.cancellation.is_set()

    expected = execute("normal")
    for mode in ("off", "subscriber", "writer"):
        assert execute(mode) == expected


def test_standard_only_records_identifiers_ranges_and_safe_summaries(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    query = Query(text="private query", collection_id="docs", snapshot_id="v1")
    context = ExecutionContext(trace_id="t", run_id="batch", snapshot_id="v1")
    source = SourceRange(block_id="b1", start=1, end=5)
    error = ContractError(
        trace_id="t",
        stage=SENTINEL,
        code=SENTINEL,
        safe_message=f"Authorization: Bearer {SENTINEL}",
        retryable=True,
    )
    observed: list[TraceEvent] = []
    result = Tracer().trace(
        context,
        EventDispatcher(JsonlWriter(path), (observed.append,)),
        lambda root: root.run("lookup", lambda span: error, source_ranges=(source,)),
        query=query,
    )
    assert result is error
    events = read_events(path, "t")
    assert observed == events
    assert events[0].query_length == 13
    assert events[0].run_id == "batch" and events[0].snapshot_id == "v1"
    ranges: Any = events[1].source_ranges
    assert ranges == (source,)
    with pytest.raises(TypeError):
        ranges[0] = source
    assert events[2].error and events[2].error.code == "STAGE_FAILED"
    assert_redacted(
        *events, path.read_text(), sentinels=(query.text, SENTINEL, "Authorization")
    )


@pytest.mark.parametrize("allow_query_text", [False, True])
def test_local_debug_requires_separate_body_permission_and_expires(
    tmp_path: Path, allow_query_text: bool
):
    path = tmp_path / "events.jsonl"
    now = 0
    debug = LocalDebug(
        ttl=timedelta(seconds=10),
        allow_query_text=allow_query_text,
        monotonic=lambda: now,
    )
    tracer = Tracer(debug=debug)
    query = Query(text="怎么重试？", collection_id="demo", snapshot_id="s")

    def run(trace_id: str):
        return tracer.trace(
            ExecutionContext(trace_id=trace_id),
            EventDispatcher(JsonlWriter(path)),
            lambda root: root.run(
                "search", lambda span: StageData(fields={"prompt": SENTINEL})
            ),
            query=query,
        )

    run("first")
    detail = debug.get("first")
    assert detail and detail.query_bytes == 15
    assert detail.query_text == (query.text if allow_query_text else None)
    now = 10
    assert debug.get("first") is None
    run("second")
    assert debug.get("second") is None
    for trace_id in ("first", "second"):
        assert read_events(path, trace_id)[0].query_length == 5
    assert_redacted(path.read_text(), sentinels=(SENTINEL, query.text))


@pytest.mark.parametrize("debug_enabled", [False, True])
def test_credentials_never_reach_records_subscribers_or_diagnostics(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture,
    debug_enabled: bool,
):
    secrets = (SENTINEL, "HEADER-SENTINEL", "TOKEN-SENTINEL")
    raw = f"api_key={secrets[0]}\nAuthorization: Basic {secrets[1]}\naccess_token={secrets[2]}"
    path = tmp_path / "events.jsonl"
    observed: list[TraceEvent] = []

    def broken(event: TraceEvent):
        raise ValueError(raw)

    dispatcher = EventDispatcher(JsonlWriter(path), (broken, observed.append))
    debug = (
        LocalDebug(ttl=timedelta(minutes=1), allow_query_text=True)
        if debug_enabled
        else None
    )
    query = Query(text=raw, collection_id="docs", snapshot_id="v")
    source = SourceRange(block_id=f"Bearer {secrets[2]}", start=0, end=4)
    context = ExecutionContext(trace_id="t", run_id=f"sk-{SENTINEL}", snapshot_id=raw)

    def fail(span: Span):
        raise TimeoutError("request timed out")

    with pytest.raises(TimeoutError) as caught:
        Tracer(debug=debug).trace(
            context,
            dispatcher,
            lambda root: root.run(raw, fail, source_ranges=(source,)),
            query=query,
        )
    assert len(observed) == 4
    if debug:
        detail = debug.get("t")
        assert detail and detail.query_text is None
    stdout, stderr = capsys.readouterr()
    assert_redacted(
        path.read_text(),
        *observed,
        caplog.text,
        stdout,
        stderr,
        caught.value,
        sentinels=secrets,
    )


def test_clock_failure_cannot_mask_a_business_error_or_taint_next_trace(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    path = tmp_path / "events.jsonl"
    dispatcher = EventDispatcher(JsonlWriter(path))
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    times = iter([start, start, None])

    def clock():
        instant = next(times, start)
        if instant is None:
            raise RuntimeError(SENTINEL)
        return instant

    tracer = Tracer(utc_now=clock)
    result = fixed_operation(
        tracer, dispatcher, ExecutionContext(trace_id="first"), "failed"
    )
    assert isinstance(result, ContractError) and result.code == "STAGE_FAILED"
    assert dispatcher.failure_count == 1
    assert read_events(path, "first")[-1].incomplete
    fixed_operation(tracer, dispatcher, ExecutionContext(trace_id="next"))
    assert not read_events(path, "next")[-1].incomplete
    assert_redacted(path.read_text(), caplog.text)


@pytest.mark.parametrize(
    "timeout", [asyncio.TimeoutError, concurrent.futures.TimeoutError]
)
def test_standard_library_timeouts_preserve_the_exception(
    tmp_path: Path, timeout: type[Exception]
):
    path = tmp_path / "events.jsonl"
    error = timeout()

    def fail(span: Span):
        raise error

    with pytest.raises(timeout) as caught:
        Tracer().trace(
            ExecutionContext(trace_id="t"),
            EventDispatcher(JsonlWriter(path)),
            lambda root: root.run("search", fail),
        )
    assert caught.value is error
    assert [event.kind for event in read_events(path, "t")] == [
        "start",
        "start",
        "timeout",
        "timeout",
    ]


@pytest.mark.parametrize("debug_enabled", [False, True])
def test_supplementary_events_cannot_bypass_redaction(
    tmp_path: Path, debug_enabled: bool
):
    path = tmp_path / "events.jsonl"
    observed: list[TraceEvent] = []
    writer = JsonlWriter(path)
    dispatcher = EventDispatcher(writer, (observed.append,))
    token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.synthetic"
    credential = "xoxb-123456789012-123456789012-Abcdefghijklmno"
    header = f"Authorization: Bearer {SENTINEL}"
    debug = (
        LocalDebug(ttl=timedelta(minutes=1), allow_query_text=True)
        if debug_enabled
        else None
    )

    def fixed(root: Span):
        event = TraceEvent(
            trace_id="extra",
            event_id="e",
            seq=1,
            span_id="s",
            stage=header,
            timestamp=datetime.now(timezone.utc),
            kind="failed",
            error=ContractError(
                code=SENTINEL,
                stage="s",
                trace_id="extra",
                safe_message=header,
                retryable=False,
            ),
        )
        dispatcher.publish(event)
        JsonlWriter(tmp_path / "extra.jsonl")(event)
        return StageData(fields={})

    Tracer(debug=debug).trace(
        ExecutionContext(trace_id="t", run_id=token, snapshot_id=credential),
        dispatcher,
        fixed,
        query=Query(text=token, collection_id="docs", snapshot_id="v"),
    )
    assert len(observed) == 3
    if debug:
        detail = debug.get("t")
        assert detail and detail.query_text is None
    assert_redacted(
        path.read_text(),
        (tmp_path / "extra.jsonl").read_text(),
        *observed,
        sentinels=(token, credential, SENTINEL),
    )


def test_local_debug_and_jsonl_share_the_callers_trace_key(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    debug = LocalDebug(ttl=timedelta(minutes=1))
    assert trace_key("search:42") == "search:42"
    for trace_id in ("search:42", "检索/42"):
        Tracer(debug=debug).trace(
            ExecutionContext(trace_id=trace_id),
            EventDispatcher(JsonlWriter(path)),
            lambda root: root.run("search", lambda span: StageData(fields={})),
            query=Query(text="abc", collection_id="docs", snapshot_id="s"),
        )
        assert debug.get(trace_id) is not None
        assert len(read_events(path, trace_id)) == 4


@pytest.mark.parametrize(
    ("code", "terminal"), [("CANCELLED", "cancelled"), ("TIMEOUT", "timeout")]
)
def test_returned_error_preserves_retryability_without_copying_message(
    tmp_path: Path, code: str, terminal: str
):
    path = tmp_path / "events.jsonl"
    error = ContractError(
        code=code,
        stage="lookup",
        trace_id="t",
        retryable=code == "TIMEOUT",
        safe_message=SENTINEL,
    )
    result = Tracer().trace(
        ExecutionContext(trace_id="t"),
        EventDispatcher(JsonlWriter(path)),
        lambda root: root.run("lookup", lambda span: error),
    )
    assert result is error
    _, _, stage_end, root_end = read_events(path, "t")
    for event in (stage_end, root_end):
        assert event.kind == terminal
        assert event.error and event.error.retryable == error.retryable
    assert_redacted(path.read_text())


def test_unwritable_jsonl_reports_safe_warnings_and_preserves_cancellation(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    path = tmp_path / SENTINEL
    path.mkdir()
    dispatcher = EventDispatcher(JsonlWriter(path))
    context = ExecutionContext(trace_id="unwritable")
    with pytest.raises(CancelledError) as failure:
        fixed_operation(Tracer(), dispatcher, context, "cancelled")
    assert context.cancellation.is_set()
    assert dispatcher.failure_count == len(caplog.records) == 4
    assert_redacted(caplog.text, failure.value)
