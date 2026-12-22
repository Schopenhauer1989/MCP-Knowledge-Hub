from datetime import UTC, datetime, timedelta

import pytest

from mcp_knowledge_hub.contracts import TraceEvent
from mcp_knowledge_hub.observability import TraceHistory
from tests.redaction import assert_redacted

NOW = datetime(2026, 12, 20, tzinfo=UTC)


def operation(trace_id, *, run="batch", at=NOW, status="success"):
    return [
        TraceEvent(
            trace_id=trace_id,
            run_id=run,
            event_id=f"{trace_id}-{i}",
            seq=i,
            span_id=span,
            parent_span_id="root" if span != "root" else None,
            stage=span,
            kind=kind,
            timestamp=at,
        )
        for i, (span, kind) in enumerate(
            [
                ("root", "start"),
                ("rank", "start"),
                ("rank", "success"),
                ("root", status),
            ],
            1,
        )
    ]


def test_restart_filters_and_pages_whole_traces_with_tied_start_times(tmp_path):
    history = TraceHistory(tmp_path)
    for batch in (
        operation("b", status="failed"),
        operation("a"),
        operation("c", run="second"),
        operation("old", at=NOW - timedelta(days=1)),
    ):
        for event in reversed(batch):
            history(event)
            history(event)
    history = TraceHistory(tmp_path)
    assert not (tmp_path / "events.jsonl").exists()
    pages = [history.query(limit=2, offset=offset) for offset in (0, 2)]
    assert [t.trace_id for page in pages for t in page] == ["a", "b", "c", "old"]
    assert [t.trace_id for t in history.query(before=NOW)] == ["old"]
    assert not history.query(component="other")
    (trace,) = history.query(
        run_id="batch", status="success", component="rank", since=NOW
    )
    assert trace.trace_id == "a"
    assert [e.seq for e in trace.events] == [1, 2, 3, 4]
    assert trace.events[1].parent_span_id == trace.events[0].span_id
    assert history.query(trace_id="b")[0].status == "failed"


def test_trace_show_recognizes_gaps_and_last_terminal_without_jsonl(
    tmp_path, monkeypatch, capsys
):
    import json
    import sys

    from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE, main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MKH__OBSERVABILITY__BACKEND", "sqlite")
    (tmp_path / "config.yaml").write_text(DEFAULT_PROFILE)
    history = TraceHistory(tmp_path)
    for event in (
        operation("unfinished")[:-1] + operation("missing")[::2] + operation("changed")
    ):
        history(event)
    history(
        operation("changed", status="failed")[-1].model_copy(
            update={"seq": 5, "event_id": "later"}
        )
    )
    for key, expected in (
        ("unfinished", "incomplete"),
        ("missing", "incomplete"),
        ("changed", "failed"),
        ("none", "not_found"),
    ):
        monkeypatch.setattr(sys, "argv", ["knowledge-hub", "trace", "show", key])
        assert main() == int(expected == "not_found")
        assert json.loads(capsys.readouterr().out)["status"] == expected


def test_historical_display_without_plugin_keeps_numeric_values_and_safe_hints(
    tmp_path, monkeypatch, capsys
):
    import json
    import sys

    import hub_stage_fixture

    from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE, main
    from tests.test_cli import enable

    monkeypatch.chdir(tmp_path)
    path = tmp_path / "config.yaml"
    path.write_text(DEFAULT_PROFILE)
    monkeypatch.setenv("MKH__OBSERVABILITY__BACKEND", "sqlite")
    enable(tmp_path, "Loaded", version="1.2")
    for metadata in (
        {"type": "integer", "unit": "calls", "label": "请求量"},
        {"type": "<script>"},
        {},
    ):
        schema = {"schema_version": "1", "properties": {"requests": metadata}}
        monkeypatch.setattr(hub_stage_fixture.Loaded, "display_schema", schema)
        monkeypatch.setattr(sys, "argv", ["knowledge-hub", "run", "body-sentinel"])
        assert main() == 0
        key = json.loads(capsys.readouterr().out)["trace_id"]
        config = path.read_text()
        path.write_text(DEFAULT_PROFILE)
        monkeypatch.setattr(sys, "argv", ["knowledge-hub", "trace", "show", key])
        assert main() == 0
        raw = capsys.readouterr().out
        assert_redacted(raw.lower(), sentinels=("body-sentinel", "<script>"))
        event = json.loads(raw)["events"][-2]
        assert event["component_version"] == "1.2"
        assert event["metrics"] == {"requests": 1}
        if "unit" in metadata:
            assert event["display_schema"] == schema
        path.write_text(config)
    assert not (tmp_path / "events.jsonl").exists()


@pytest.mark.parametrize("label", ["<b>PROMPT_SENTINEL</b>", "Key sk-SENTINEL"])
def test_log_history_and_explicit_export_exclude_credentials_and_bodies(
    tmp_path, label
):
    import json

    from mcp_knowledge_hub.observability.events import local_dispatcher

    dispatcher = local_dispatcher(str(tmp_path), (), jsonl=True)
    for event in operation("public"):
        dispatcher.publish(
            event.model_copy(
                update={
                    "component_version": "sk-KEY_SENTINEL",
                    "run_id": "Authorization: Bearer HEADER_SENTINEL",
                    "metrics": {"known": 3, "token_SENTINEL": 99},
                    "display_schema": {
                        "properties": {
                            "known": {
                                "unit": "secret_SENTINEL",
                                "script": "BODY_SENTINEL",
                                "label": label,
                                "title": "ANSWER_SENTINEL",
                            }
                        }
                    },
                }
            )
        )
    history = TraceHistory(tmp_path)
    (trace,) = history.query()
    assert trace.status == "success"
    exported = tmp_path / "export.jsonl"
    assert history.export_jsonl(exported, trace_id="public") == 4
    assert_redacted(
        trace,
        (tmp_path / "events.jsonl").read_text(),
        exported.read_text(),
        sentinels=("SENTINEL",),
    )
    assert [
        json.loads(line)["metrics"] for line in exported.read_text().splitlines()
    ] == [{"known": 3}] * 4


def test_cleanup_expires_whole_traces_and_forgets_deleted_content_only(tmp_path):
    from mcp_knowledge_hub.contracts import SourceRange
    from mcp_knowledge_hub.contracts.execution import IngestProgress
    from mcp_knowledge_hub.observability.events import local_dispatcher

    dispatcher = local_dispatcher(str(tmp_path), (), jsonl=True)
    for event in operation("expired", at=NOW - timedelta(days=3)) + operation(
        "current"
    ):
        dispatcher.publish(event)
    for event in operation("deleted"):
        dispatcher.publish(
            event.model_copy(
                update={
                    "ingest": IngestProgress(document_id="b" * 64, version_id="a" * 64),
                    "source_ranges": (
                        SourceRange(block_id="old-block", start=0, end=10),
                    ),
                    "metrics": {"unique_metric": 34},
                    "query_length": 128,
                }
            )
        )
    history = TraceHistory(tmp_path)
    assert history.cleanup(retention_days=4, now=NOW) == 0
    assert history.cleanup(retention_days=2, now=NOW) == 1
    history.forget_documents({"b" * 64})
    assert not history.query(trace_id="expired")
    assert history.query(trace_id="current")[0].events == tuple(operation("current"))
    (old,) = history.query(trace_id="deleted")
    assert old.status == "success" and len(old.events) == 4
    log = (tmp_path / "events.jsonl").read_text()
    assert_redacted(
        old,
        log,
        sentinels=("expired", "old-block", "unique_metric", "a" * 64, "b" * 64),
    )
    assert "query_length" not in old.model_dump_json(exclude_none=True)
    assert "query_length" not in log


def test_deleting_document_clears_its_history_even_when_capture_is_now_disabled(
    tmp_path,
):
    from mcp_knowledge_hub.bootstrap import Registry
    from tests.test_ingest_cache import profile

    config = profile(tmp_path)
    root = tmp_path / "source"
    root.mkdir()
    source = root / "only.txt"
    source.write_text("body-sentinel")
    history = TraceHistory(config.workspace)
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, root)
        (trace,) = history.query(component="ingest")
        assert trace.events[-1].ingest
        config.features.observability = False
        source.unlink()
        registry.ingestion(workspace).sync(root, "default", dry_run=False)
        (record,) = history.query(trace_id=trace.trace_id)
        assert record.status == "published"
        assert all(not event.ingest for event in record.events)


@pytest.mark.parametrize("recover", ["cleanup", "reopen", "sync"])
@pytest.mark.parametrize("provider", ["memory", "chroma"])
def test_trace_failure_during_deletion_is_diagnosed_without_changing_publication(
    tmp_path, caplog, recover, provider
):
    from mcp_knowledge_hub.bootstrap import Registry
    from tests.test_ingest_cache import profile

    config = profile(tmp_path)
    config.providers.vector_store[config.active.vector_store].provider = provider
    root = tmp_path / "source"
    root.mkdir()
    source = root / "only.txt"
    source.write_text("body-sentinel")
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, root)
        history = TraceHistory(config.workspace)
        (old,) = history.query(component="ingest")
        assert old.events[-1].ingest and old.events[-1].ingest.version_id
        version = old.events[-1].ingest.version_id
        db = tmp_path / "workspace" / "traces.sqlite3"
        saved = db.rename(tmp_path / "backup")
        db.write_bytes(b"interrupted")
        source.unlink()
        report = registry.ingestion(workspace).sync(root, "default", dry_run=False)
        assert report.status == "published"
        assert "trace cleanup failed" in caplog.text
        assert_redacted(caplog.text, sentinels=("body-sentinel",))
        saved.replace(db)
        if recover == "sync":
            registry.ingestion(workspace).sync(root, "default", dry_run=False)
    if recover == "cleanup":
        history.cleanup(retention_days=30)
    elif recover == "reopen":
        with Registry(config) as registry, registry.workspace():
            pass
    (record,) = history.query(trace_id=old.trace_id)
    assert record.status == "published"
    export = tmp_path / "export.jsonl"
    history.export_jsonl(export)
    assert_redacted(
        record,
        export.read_text(),
        (db.parent / "events.jsonl").read_text(),
        sentinels=(version,),
    )


def test_local_export_and_cleanup_follow_configured_retention(
    tmp_path, monkeypatch, capsys
):
    import json
    import sys

    from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE, main

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(DEFAULT_PROFILE)
    history = TraceHistory(tmp_path)
    for event in operation("older", at=datetime.now(UTC) - timedelta(days=3)):
        history(event)
    monkeypatch.setenv("MKH__OBSERVABILITY__RETENTION_DAYS", "2")
    monkeypatch.setattr(
        sys,
        "argv",
        ["knowledge-hub", "trace", "export", "sample.jsonl", "--trace-id", "older"],
    )
    assert main() == 0
    assert json.loads(capsys.readouterr().out) == {"events": 4}
    monkeypatch.setattr(sys, "argv", ["knowledge-hub", "trace", "cleanup"])
    from mcp_knowledge_hub.bootstrap import Registry, resolve_config

    config = resolve_config(tmp_path / "config.yaml", environ={})
    with Registry(config) as registry, registry.workspace():
        assert main() == 2
        assert "busy" in capsys.readouterr().out
        assert history.query()
    assert main() == 0
    assert json.loads(capsys.readouterr().out) == {"expired": 1}
    assert not history.query()


def test_duplicate_delivery_cannot_duplicate_the_log_and_broken_log_marks_loss(
    tmp_path,
):
    from mcp_knowledge_hub.observability.events import local_dispatcher

    dispatcher = local_dispatcher(str(tmp_path), (), jsonl=True)
    for event in operation("one"):
        dispatcher.publish(event)
        dispatcher.publish(event)
    log = tmp_path / "events.jsonl"
    assert len(log.read_text().splitlines()) == 4
    log.unlink()
    log.mkdir()
    for event in operation("other"):
        dispatcher.publish(event)
    assert TraceHistory(tmp_path).query(trace_id="other")[0].status == "incomplete"


def test_first_open_imports_existing_jsonl_once_and_keeps_safe_units(tmp_path):
    from mcp_knowledge_hub.observability import JsonlWriter

    writer = JsonlWriter(tmp_path / "events.jsonl")
    for event in operation("earlier"):
        writer(
            event.model_copy(
                update={
                    "metrics": {"token_count": 15, "rate": 5.0},
                    "display_schema": {"properties": {"rate": {"unit": "requests/s"}}},
                }
            )
        )
    history = TraceHistory(tmp_path)
    assert history.cleanup(retention_days=1, now=NOW) == 0
    (trace,) = history.query()
    assert trace.status == "success"
    assert trace.events[-1].metrics == {"token_count": 15, "rate": 5.0}
    assert trace.events[-1].display_schema == {
        "properties": {"rate": {"unit": "requests/s"}}
    }
    writer(operation("later")[0])
    assert not TraceHistory(tmp_path).query(trace_id="later")


def test_unwritable_log_does_not_roll_back_deletion_in_history(tmp_path, monkeypatch):
    from pathlib import Path

    import pytest

    from mcp_knowledge_hub.contracts.execution import IngestProgress
    from mcp_knowledge_hub.observability.events import local_dispatcher

    dispatcher = local_dispatcher(str(tmp_path), (), jsonl=True)
    for event in operation("removed"):
        dispatcher.publish(
            event.model_copy(update={"ingest": IngestProgress(document_id="b" * 64)})
        )

    def deny_replace(*args):
        raise PermissionError

    history = TraceHistory(tmp_path)
    with monkeypatch.context() as blocked:
        blocked.setattr(Path, "replace", deny_replace)
        with pytest.raises(PermissionError):
            history.forget_documents({"b" * 64})
    assert history.query()[0].events[-1].ingest is None
    history.cleanup(retention_days=30, now=NOW)
    assert "b" * 64 not in (tmp_path / "events.jsonl").read_text()


def test_cleanup_cannot_restore_deleted_ids_or_lose_concurrent_appends(
    tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from threading import Event

    from mcp_knowledge_hub.contracts.execution import IngestProgress
    from mcp_knowledge_hub.observability.events import local_dispatcher

    writer = local_dispatcher(str(tmp_path), (), jsonl=True)
    for event in operation("removed"):
        writer.publish(
            event.model_copy(update={"ingest": IngestProgress(document_id="b" * 64)})
        )
    replace = Path.replace
    replacing, resume = Event(), Event()

    def pause_first_replace(path, target):
        if not replacing.is_set():
            replacing.set()
            assert resume.wait(5)
        return replace(path, target)

    def publish_changes():
        TraceHistory(tmp_path).forget_documents({"b" * 64})
        for event in operation("new"):
            assert writer.publish(event)

    monkeypatch.setattr(Path, "replace", pause_first_replace)
    with ThreadPoolExecutor(max_workers=2) as pool:
        cleanup = pool.submit(TraceHistory(tmp_path).cleanup, retention_days=1, now=NOW)
        assert replacing.wait(5)
        try:
            assert TraceHistory(tmp_path).query()[0].status == "success"
            writing = pool.submit(publish_changes)
            try:
                writing.result(timeout=0.2)
            except TimeoutError:
                pass
        finally:
            resume.set()
        cleanup.result()
        writing.result()

    log = (tmp_path / "events.jsonl").read_text()
    assert_redacted(log, *TraceHistory(tmp_path).query(), sentinels=("b" * 64,))
    assert [
        TraceEvent.model_validate_json(line).trace_id for line in log.splitlines()
    ] == ["removed"] * 4 + ["new"] * 4
