import json
import sys
from pathlib import Path

import pytest

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry
from mcp_knowledge_hub.interfaces.cli import main
from mcp_knowledge_hub.observability.events import read_trace
from tests.test_ingest_cache import profile, search


def mixed(root: Path):
    config = profile(root)
    source = root / "docs"
    source.mkdir()
    (source / "prior.txt").write_text("baseline")
    with Registry(config) as registry, registry.workspace() as workspace:
        baseline = registry.ingest(workspace, source)
        assert baseline.status == "published"
        (ref,) = search(registry, workspace, "baseline").context
        (source / "prior.txt").write_bytes(b"\xff")
        (source / "new.pdf").write_bytes(b"broken")
        (source / "notes.md").write_text("proposal")
        (source / "ignored.bin").write_bytes(b"ignored")
        report = registry.ingest(workspace, source)
        assert report.status == "failed"
    return config, report, ref


def test_job_lists_document_outcomes_and_old_evidence_after_restart(tmp_path):
    config, report, ref = mixed(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        job = workspace.manifest.job(report.run_id)
        assert job.status == "failed"
        assert job.trace_id == report.trace_id
        docs = {item.source_key: item for item in job.documents}
        assert len({item.trace_id for item in docs.values()}) == 4
        assert docs["ignored.bin"].status == "skipped"
        assert docs["notes.md"].status == "staged"
        assert docs["prior.txt"].status == docs["new.pdf"].status == "failed"
        assert (
            docs["prior.txt"].error
            and docs["prior.txt"].error.code == "INVALID_ENCODING"
        )
        assert docs["new.pdf"].error and docs["new.pdf"].error.code == "INVALID_SOURCE"
        assert search(registry, workspace, "baseline").context == (ref,)
        assert read_evidence(workspace, ref.evidence_id, None) == ref


def test_cancel_resume_twice_preserves_only_matching_staged_work(tmp_path):
    config = profile(tmp_path)
    config.ingestion.cache = []
    source = tmp_path / "docs"
    source.mkdir()
    first = source / "a.txt"
    first.write_text("zebra")
    (source / "b.html").write_text("<p>elephant</p>")
    with Registry(config) as registry, registry.workspace() as workspace:

        def cancel(event):
            if event.kind == "staged":
                workspace.manifest.cancel_job(event.run_id)

        report = registry.ingest(workspace, source, subscribers=(cancel,))
        job = workspace.manifest.job(report.run_id)
        assert report.status == job.status == "cancelled"
        assert [d.status for d in job.documents] == ["staged", "pending"]

    first.write_text("different")
    with Registry(config) as registry, registry.workspace() as workspace:
        jobs = registry.ingestion(workspace)
        with pytest.raises(ValueError, match="changed"):
            jobs.resume(report.run_id)
        first.write_text("zebra")
        resumed = jobs.resume(report.run_id)
        assert resumed.status == "published"
        assert [d.status for d in resumed.documents] == ["published", "published"]
        assert resumed.documents[0].trace_id == job.documents[0].trace_id
        assert resumed.generation == job.generation
        for _ in range(2):
            assert jobs.resume(report.run_id) == resumed
            result = search(registry, workspace, "zebra")
            assert result.snapshot_id == resumed.generation
            assert sorted(c.text.strip() for c in result.context) == [
                "elephant",
                "zebra",
            ]


def test_retry_selected_document_and_auto_publish(tmp_path, monkeypatch, capsys):
    config, report, _ = mixed(tmp_path)
    monkeypatch.chdir(tmp_path)

    def command(*args, expected=0):
        monkeypatch.setattr(sys, "argv", ["knowledge-hub", "job", *args])
        assert main() == expected
        return json.loads(capsys.readouterr().out)

    status = command("status", report.run_id)
    docs = {item["source_key"]: item for item in status["documents"]}
    (tmp_path / "docs/prior.txt").write_text("repaired")
    retried = command(
        "retry", report.run_id, docs["prior.txt"]["document_id"], expected=1
    )
    assert retried["status"] == "failed"
    updates = {item["source_key"]: item for item in retried["documents"]}
    assert updates["prior.txt"]["status"] == "staged"
    assert updates["notes.md"] == docs["notes.md"]
    assert updates["new.pdf"] == docs["new.pdf"]
    from tests.pdf import write_pdf

    write_pdf(tmp_path / "docs/new.pdf", "paper")
    published = command("retry", report.run_id, docs["new.pdf"]["document_id"])
    assert published["status"] == "published"
    assert sorted(d["status"] for d in published["documents"]) == ["published"] * 3 + [
        "skipped"
    ]
    assert command("resume", report.run_id) == published
    with Registry(config) as registry, registry.workspace() as workspace:
        result = search(registry, workspace, "repaired")
        assert result.snapshot_id == published["generation"]
        item = next(i for i in result.context if i.text == "repaired")
        assert read_evidence(workspace, item.evidence_id, None) == item


def test_confirmed_partial_publish_retains_prior_and_excludes_new_failure(tmp_path):
    config, report, ref = mixed(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        jobs = registry.ingestion(workspace)
        preview = jobs.preview(report.run_id)
        assert preview.publish == ("notes.md",)
        assert preview.retain == ("prior.txt",)
        assert preview.exclude == ("new.pdf",)
        with pytest.raises(ValueError, match="confirmation"):
            jobs.publish(report.run_id, "unreviewed")
        assert search(registry, workspace, "proposal").context == (ref,)
        result = jobs.publish(report.run_id, preview.confirmation)
        assert result.status == "partial"
        published = next(d for d in result.documents if d.status == "published")
        trace = read_trace(config.workspace, published.trace_id)
        assert trace.status == "published"
        assert any(event.kind == "failed" for event in trace.events)
        assert trace.events[-1].ingest.version_id == published.version_id
        assert {d.source_key: d.status for d in result.documents} == {
            "prior.txt": "failed",
            "new.pdf": "failed",
            "notes.md": "published",
            "ignored.bin": "skipped",
        }
        assert jobs.resume(report.run_id) == result
        active = search(registry, workspace, "proposal")
        assert active.snapshot_id == report.generation
        assert active.candidates[0].route_ranks.keys() == {"dense", "bm25"}
        assert sorted(c.text for c in active.context) == ["baseline", "proposal"]
        assert read_evidence(workspace, ref.evidence_id, None) == ref


def test_discard_preserves_history_and_refuses_stale_confirmation(tmp_path):
    config, report, ref = mixed(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        jobs = registry.ingestion(workspace)
        preview = jobs.preview(report.run_id)
        discarded = jobs.discard(report.run_id)
        assert discarded.status == "discarded"
    with Registry(config) as registry, registry.workspace() as workspace:
        jobs = registry.ingestion(workspace)
        assert workspace.manifest.job(report.run_id) == discarded
        with pytest.raises(ValueError, match="discarded"):
            jobs.publish(report.run_id, preview.confirmation)
        with pytest.raises(ValueError, match="discarded"):
            jobs.resume(report.run_id)
        assert search(registry, workspace, "proposal").context == (ref,)
        assert read_evidence(workspace, ref.evidence_id, None) == ref


@pytest.mark.parametrize(
    ("responses", "status", "code"),
    [
        ([429, 200], "published", None),
        ([503, 503, 503], "failed", "SERVICE_UNAVAILABLE"),
        ([401], "failed", "REQUEST_REJECTED"),
    ],
)
def test_job_bounds_transient_retries_and_preserves_nonretryable_error(
    tmp_path, responses, status, code
):
    import httpx

    from tests.test_remote_retrieval import ENV, remote, vectors

    statuses = iter(responses)

    def respond(request):
        response = next(statuses)
        return vectors(request) if response == 200 else httpx.Response(response)

    path = tmp_path / "doc.txt"
    path.write_text("Tokyo")
    with (
        Registry(
            remote(workspace=str(tmp_path)),
            environ=ENV,
            embedding_transport=httpx.MockTransport(respond),
        ) as registry,
        registry.workspace() as workspace,
    ):
        report = registry.ingest(workspace, path)
        job = workspace.manifest.job(report.run_id)
        (doc,) = job.documents
        assert doc.status == job.status == status
        assert (doc.error.code if doc.error else None) == code
        assert doc.attempts == len(responses)


@pytest.mark.parametrize(
    ("stage", "kind"),
    [
        ("upsert", "success"),
        ("sparse", "success"),
        ("publish", "start"),
        ("publish", "success"),
    ],
)
def test_resume_crashed_job_twice_with_both_indexes(tmp_path, stage, kind):
    import subprocess

    config = profile(tmp_path)
    source = tmp_path / "notes.txt"
    source.write_text("baseline")
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
    source.write_text("replacement")
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); from tests.test_recovery import crash_ingest; crash_ingest(*sys.argv[2:])",
            str(Path(__file__).resolve().parents[1]),
            stage,
            kind,
        ],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert child.returncode == 71, child.stderr
    run_id, generation = child.stdout.split()
    for attempt in range(2):
        with Registry(config) as registry, registry.workspace() as workspace:
            assert run_id in workspace.manifest.job_ids()
            status = workspace.manifest.job(run_id).status
            assert status == (
                "published"
                if attempt or (stage, kind) == ("publish", "success")
                else "interrupted"
            )
            recovered = registry.ingestion(workspace).resume(run_id)
            assert recovered.status == "published"
            assert recovered.generation == generation
            result = search(registry, workspace, "replacement")
            assert result.snapshot_id == generation
            (candidate,) = result.candidates
            assert candidate.route_ranks == {"dense": 1, "bm25": 1}
            (item,) = result.context
            assert item.text == "replacement"
            assert read_evidence(workspace, item.evidence_id, None) == item


def test_cli_cancel_during_ingest_keeps_a_resumable_job(tmp_path, monkeypatch, capsys):
    import signal

    profile(tmp_path)
    source = tmp_path / "notes.txt"
    source.write_text("sample")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["knowledge-hub", "ingest", str(source)])

    def cancel(event):
        if event.kind == "staged":
            signal.raise_signal(signal.SIGINT)

    assert main(subscribers=(cancel,)) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "cancelled"
    monkeypatch.setattr(
        sys, "argv", ["knowledge-hub", "job", "resume", report["run_id"]]
    )
    assert main() == 0
    job = json.loads(capsys.readouterr().out)
    assert job["status"] == "published"
    assert job["generation"] == report["generation"]


def test_failure_after_vector_write_excludes_unstaged_entry_on_partial_publish(
    tmp_path, monkeypatch
):
    from chromadb import Collection

    config = profile(tmp_path)
    source = tmp_path / "docs"
    source.mkdir()
    (source / "a.txt").write_text("listed")
    (source / "b.txt").write_text("unlisted")
    upsert = Collection.upsert
    writes = 0

    def fail_after_write(self, **values):
        nonlocal writes
        upsert(self, **values)
        writes += 1
        if writes == 2:
            raise OSError

    with Registry(config) as registry, registry.workspace() as workspace:
        with monkeypatch.context() as patch:
            patch.setattr(Collection, "upsert", fail_after_write)
            report = registry.ingest(workspace, source)
        jobs = registry.ingestion(workspace)
        preview = jobs.preview(report.run_id)
        assert preview.exclude == ("b.txt",)
        assert jobs.publish(report.run_id, preview.confirmation).status == "partial"
        (item,) = search(registry, workspace, "unlisted").context
        assert item.text == "listed"


def test_partial_publish_reencodes_retained_evidence_in_changed_space(tmp_path):
    import httpx

    from tests.test_remote_retrieval import ENV, remote, vectors

    config = remote(workspace=str(tmp_path))
    source = tmp_path / "docs"
    source.mkdir()
    path = source / "prior.txt"
    path.write_text("Tokyo")
    with (
        Registry(
            config, environ=ENV, embedding_transport=httpx.MockTransport(vectors)
        ) as registry,
        registry.workspace() as workspace,
    ):
        registry.ingest(workspace, path)
        (ref,) = search(registry, workspace, "Tokyo").context
        config.models["vector"].revision = "v2"
        with Registry(
            config, environ=ENV, embedding_transport=httpx.MockTransport(vectors)
        ) as updated:
            path.write_bytes(b"\xff")
            (source / "added.txt").write_text("Paris")
            report = updated.ingest(workspace, source)
            jobs = updated.ingestion(workspace)
            preview = jobs.preview(report.run_id)
            assert jobs.publish(report.run_id, preview.confirmation).status == "partial"
            current = search(updated, workspace, "Tokyo")
            assert current.context[0] == ref
            assert current.candidates[0].route_ranks == {"dense": 1, "bm25": 1}


def test_job_tracks_failed_input_version_without_tracing_and_rejects_processing_changes(
    tmp_path,
):
    config = profile(tmp_path)
    config.features.observability = False
    source = tmp_path / "docs"
    source.mkdir()
    (source / "a.txt").write_text("valid")
    (source / "b.txt").write_bytes(b"\xff")
    with Registry(config) as registry, registry.workspace() as workspace:
        report = registry.ingest(workspace, source)
        first, failed = workspace.manifest.job(report.run_id).documents
        assert first.version_id and failed.version_id
        assert first.version_id != failed.version_id
    config.ingestion.transform = "none"
    with Registry(config) as registry, registry.workspace() as workspace:
        with pytest.raises(ValueError, match="Processing changed"):
            registry.ingestion(workspace).resume(report.run_id)


def test_failed_discovery_and_unchanged_import_are_queryable(tmp_path):
    config = profile(tmp_path)
    source = tmp_path / "docs" / "notes.txt"
    with Registry(config) as registry, registry.workspace() as workspace:
        failed = registry.ingest(workspace, source)
        source.parent.mkdir()
        source.write_text("repaired")
        prior = registry.ingest(workspace, source)
        repeated = registry.ingest(workspace, source)
        assert prior.generation == repeated.generation
    with Registry(config) as registry, registry.workspace() as workspace:
        status = workspace.manifest.job(failed.run_id)
        assert status.status == "failed"
        assert status.error and status.error.code == "FILE_NOT_FOUND"
        job = workspace.manifest.job(repeated.run_id)
        assert job.status == "published"
        assert job.documents[0].reason == "unchanged"
        assert registry.ingestion(workspace).resume(job.run_id) == job


def test_retry_restored_baseline_invalidates_previous_approval(tmp_path):
    config, report, ref = mixed(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        jobs = registry.ingestion(workspace)
        preview = jobs.preview(report.run_id)
        previous = next(
            d
            for d in workspace.manifest.job(report.run_id).documents
            if d.source_key == "prior.txt"
        )
        (tmp_path / "docs/prior.txt").write_text("baseline")
        result = jobs.resume(report.run_id, retry=previous.document_id)
        assert any(
            d.source_key == "prior.txt" and d.status == "staged"
            for d in result.documents
        )
        with pytest.raises(ValueError, match="confirmation"):
            jobs.publish(report.run_id, preview.confirmation)
        assert search(registry, workspace, "baseline").context == (ref,)
        (tmp_path / "sibling.txt").write_text("sibling")
        registry.ingest(workspace, tmp_path / "sibling.txt")
        with pytest.raises(ValueError, match="snapshot changed"):
            jobs.resume(report.run_id)


@pytest.mark.parametrize(
    "failures,expected",
    [(("Paris",), "published"), (("Tokyo", "Paris", "Paris"), "failed")],
)
def test_retained_encoding_shares_the_import_retry_budget(tmp_path, failures, expected):
    import httpx

    from tests.test_remote_retrieval import ENV, remote, vectors

    config = remote(workspace=str(tmp_path))
    selected = tmp_path / "selected.txt"
    retained = tmp_path / "retained.txt"
    selected.write_text("Tokyo")
    retained.write_text("Paris")
    pending = list(failures)

    def respond(request):
        if pending and json.loads(request.content)["input"] == [pending[0]]:
            pending.pop(0)
            return httpx.Response(429)
        return vectors(request)

    with (
        Registry(
            config, environ=ENV, embedding_transport=httpx.MockTransport(vectors)
        ) as initial,
        initial.workspace() as workspace,
    ):
        initial.ingest(workspace, selected)
        initial.ingest(workspace, retained)
        config.models["vector"].revision = "v2"
        with Registry(
            config, environ=ENV, embedding_transport=httpx.MockTransport(respond)
        ) as updated:
            report = updated.ingest(workspace, selected)
            assert report.status == expected and not pending
            if expected == "published":
                assert search(updated, workspace, "Paris").context[0].text == "Paris"
            else:
                assert report.error and report.error.code == "RATE_LIMITED"


def test_resume_rejects_changed_input_before_reusing_a_dense_index(tmp_path):
    config = profile(tmp_path)
    source = tmp_path / "docs"
    source.mkdir()
    (source / "a.txt").write_text("first")
    pending = source / "b.txt"
    pending.write_text("second")
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
    route = config.retrieval.routes[1]
    route.tokenizer = "jieba"
    route.tokenizer_fallback = "cjk_mixed"
    with Registry(config) as registry, registry.workspace() as workspace:

        def cancel(event):
            if event.kind == "staged":
                workspace.manifest.cancel_job(event.run_id)

        report = registry.ingest(workspace, source, subscribers=(cancel,))
        before = workspace.manifest.job(report.run_id)
        assert before.status == "cancelled"
    pending.write_text("changed")
    with Registry(config) as registry, registry.workspace() as workspace:
        service = registry.ingestion(workspace)
        with pytest.raises(ValueError, match="changed"):
            service.resume(report.run_id)
        assert workspace.manifest.job(report.run_id) == before
        pending.write_text("second")
        assert service.resume(report.run_id).status == "published"
        assert search(registry, workspace, "second").context[0].text == "second"
