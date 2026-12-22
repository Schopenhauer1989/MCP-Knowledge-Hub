import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry
from mcp_knowledge_hub.contracts import ContractError
from mcp_knowledge_hub.interfaces.cli import main
from mcp_knowledge_hub.observability.events import read_trace

from .test_ingest_cache import profile, search
from .test_llm_rerank import judge


def test_preview_scopes_changes_to_the_bound_source_without_revoking_evidence(
    tmp_path: Path, monkeypatch, capsys
):
    config = profile(tmp_path)
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    original = left / "same.txt"
    original.write_text("atlas")
    (right / "same.txt").write_text("elsewhere")
    (left / "update.txt").write_text("initial")
    (left / "stable.txt").write_text("steady")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, left).status == "published"
        assert registry.ingest(workspace, right).status == "published"
        original.rename(left / "renamed.txt")
        (left / "update.txt").write_text("changed")
        assert registry.ingest(workspace, left / "stable.txt").status == "published"
        before = search(registry, workspace, "atlas")
        assert {item.text for item in before.context} == {
            "atlas",
            "elsewhere",
            "initial",
            "steady",
        }

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["knowledge-hub", "sync", "left", "--dry-run"])
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "preview"
    assert result["changes"] == {
        "added": ["renamed.txt"],
        "modified": ["update.txt"],
        "unchanged": ["stable.txt"],
        "missing": ["same.txt"],
        "skipped": [],
    }
    with Registry(config) as registry, registry.workspace() as workspace:
        assert search(registry, workspace, "atlas").snapshot_id == before.snapshot_id
        for item in before.context:
            assert read_evidence(workspace, item.evidence_id, None) == item


@pytest.mark.parametrize("failure", ["root", "denied", "interrupted", "cancelled"])
def test_incomplete_scan_never_infers_missing_files(
    tmp_path: Path, monkeypatch, failure
):
    config = profile(tmp_path)
    root = tmp_path / "source"
    child = root / "child"
    child.mkdir(parents=True)
    lost = root / "old.txt"
    lost.write_text("atlas")
    (child / "kept.txt").write_text("steady")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, root).status == "published"
        before = search(registry, workspace, "atlas")
        lost.unlink()
        if failure == "root":
            root.rename(tmp_path / "unavailable")
            expected = "FILE_NOT_FOUND"
        else:
            scandir = os.scandir

            def interrupted(path):
                if str(path) == str(child):
                    if failure == "denied":
                        raise PermissionError
                    if failure == "cancelled":
                        raise KeyboardInterrupt
                    raise InterruptedError
                return scandir(path)

            monkeypatch.setattr(os, "scandir", interrupted)
            expected = "ACCESS_DENIED" if failure == "denied" else "INTERRUPTED"

        for dry_run in (True, False):
            report = registry.ingestion(workspace).sync(
                root, "default", dry_run=dry_run
            )
            assert report.status == "failed" and not report.scan_complete
            assert report.error and report.error.code == expected
            assert report.changes is None
            assert (
                search(registry, workspace, "atlas").snapshot_id == before.snapshot_id
            )
            for item in before.context:
                assert read_evidence(workspace, item.evidence_id, None) == item


def test_sync_removes_only_missing_members_and_revokes_their_previous_citations(
    tmp_path: Path, monkeypatch, capsys
):
    config = profile(tmp_path)
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    old = left / "same.txt"
    old.write_text("atlas")
    (right / "same.txt").write_text("elsewhere")
    (left / "stable.txt").write_text("steady")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, left).status == "published"
        assert registry.ingest(workspace, right).status == "published"
        old.unlink()
        (left / "new.txt").write_text("fresh")
        assert registry.ingest(workspace, left).status == "published"
        before = search(registry, workspace, "atlas")
        deleted = next(item for item in before.context if item.text == "atlas")
        retained = next(item for item in before.context if item.text == "elsewhere")
        assert read_evidence(workspace, deleted.evidence_id, None) == deleted

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["knowledge-hub", "sync", "left"])
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "published" and report["scan_complete"]
    assert report["changes"]["missing"] == ["same.txt"]
    with Registry(config) as registry, registry.workspace() as workspace:
        result = search(registry, workspace, "atlas")
        assert result.snapshot_id != before.snapshot_id
        assert {item.text for item in result.context} == {
            "elsewhere",
            "steady",
            "fresh",
        }
        assert all(c.route_ranks.keys() == {"dense"} for c in result.candidates)
        assert search(registry, workspace, "elsewhere").candidates[0].route_ranks == {
            "dense": 1,
            "bm25": 1,
        }
        assert read_evidence(workspace, retained.evidence_id, None) == retained
        revoked = read_evidence(workspace, deleted.evidence_id, None)
        assert (
            isinstance(revoked, ContractError)
            and revoked.code == "EVIDENCE_UNAVAILABLE"
        )


def test_sync_of_empty_source_can_remove_the_last_document(tmp_path: Path):
    config = profile(tmp_path)
    root = tmp_path / "source"
    root.mkdir()
    only = root / "only.txt"
    only.write_text("atlas")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, root).status == "published"
        (deleted,) = search(registry, workspace, "atlas").context
        only.unlink()
        result = registry.ingestion(workspace).sync(root, "default", dry_run=False)
        assert result.status == "published"
        assert result.changes and result.changes.missing == ["only.txt"]
        assert search(registry, workspace, "atlas").candidates == ()
        revoked = read_evidence(workspace, deleted.evidence_id, None)
        assert (
            isinstance(revoked, ContractError)
            and revoked.code == "EVIDENCE_UNAVAILABLE"
        )
        repeat = registry.ingestion(workspace).sync(root, "default", dry_run=False)
        assert (
            repeat.status == "published"
            and repeat.changes
            and not repeat.changes.missing
        )


def test_reimporting_identical_bytes_does_not_reauthorize_deleted_versions(
    tmp_path: Path,
):
    config = profile(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    source = root / "doc.txt"
    source.write_text("atlas")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, root).status == "published"
        (old,) = search(registry, workspace, "atlas").context
        source.unlink()
        assert (
            registry.ingestion(workspace).sync(root, "default", dry_run=False).status
            == "published"
        )
    source.write_text("atlas")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, root).status == "published"
        (new,) = search(registry, workspace, "atlas").context
        assert read_evidence(workspace, new.evidence_id, None) == new
        revoked = read_evidence(workspace, old.evidence_id, None)
        assert (
            isinstance(revoked, ContractError)
            and revoked.code == "EVIDENCE_UNAVAILABLE"
        )


def reranking_registry(tmp_path, respond):
    return judge(
        respond,
        policy="fallback",
        workspace=str(tmp_path / "data"),
        models={"fixed": {"name": "fixed-vector", "revision": "fixture-v1"}},
        providers={
            "embedding": {"fixed": {"provider": "fake", "model_ref": "fixed"}},
            "vector_store": {"memory": {"provider": "memory"}},
        },
        active={"embedding": "fixed", "vector_store": "memory", "reranker": "judge"},
    )


def test_queued_search_checks_revocation_before_sending_candidate_text(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event

    occupied = Barrier(5, timeout=5)
    queued, release = Event(), Event()
    prompts = []

    def respond(prompt):
        prompts.append(prompt)
        if prompt["query"] == "earlier":
            occupied.wait()
            release.wait(5)
        return json.dumps(list(prompt["candidates"]))

    def mark_queued(event):
        if event.stage == "rerank" and event.kind == "start":
            queued.set()

    root = tmp_path / "root"
    root.mkdir()
    source = root / "doc.txt"
    source.write_text("atlas")
    with (
        reranking_registry(tmp_path, respond) as registry,
        registry.workspace() as workspace,
        ThreadPoolExecutor(max_workers=5) as pool,
    ):
        assert registry.ingest(workspace, root).status == "published"
        try:
            for _ in range(4):
                pool.submit(registry.search, workspace, "earlier", "default")
            occupied.wait()
            search_result = pool.submit(
                registry.search, workspace, "later", "default", (mark_queued,)
            )
            assert queued.wait(5)
            source.unlink()
            assert (
                registry.ingestion(workspace)
                .sync(root, "default", dry_run=False)
                .status
                == "published"
            )
        finally:
            release.set()
        result = search_result.result(5)
        assert len(prompts) == 4
        assert (
            isinstance(result, ContractError) and result.code == "EVIDENCE_UNAVAILABLE"
        )


@pytest.mark.parametrize(
    "stage,kind",
    [
        ("root", "start"),
        ("rerank", "start"),
        ("context", "success"),
        ("root", "success"),
    ],
)
def test_search_lease_does_not_override_revocation_during_query(
    tmp_path: Path, stage, kind
):
    prompts = []
    events = []

    def respond(prompt):
        prompts.append(prompt)
        return json.dumps(list(prompt["candidates"]))

    registry = reranking_registry(tmp_path, respond)
    root = tmp_path / "root"
    root.mkdir()
    source = root / "doc.txt"
    source.write_text("atlas")
    with registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, root).status == "published"
        outcomes = []

        def revoke(event):
            events.append(event)
            if event.stage == stage and event.kind == kind:
                source.unlink()
                outcomes.append(
                    registry.ingestion(workspace)
                    .sync(root, "default", dry_run=False)
                    .status
                )

        result = registry.search(workspace, "atlas", "default", (revoke,))
        assert outcomes == ["published"]
        if kind == "start":
            assert prompts == []
        assert (
            isinstance(result, ContractError) and result.code == "EVIDENCE_UNAVAILABLE"
        )
        assert read_trace(str(tmp_path / "data"), result.trace_id).status == "failed"
        assert events[-1].stage == "root" and events[-1].kind == "failed"


def test_sync_rebuilds_retained_sources_in_a_new_embedding_space(tmp_path: Path):
    class Updated(Registry):
        def embedding(self):
            original = super().embedding()
            return replace(
                original,
                space=original.space.model_copy(update={"revision": "fixture-v2"}),
            )

    config = profile(tmp_path)
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    old = left / "same.txt"
    old.write_text("atlas")
    (right / "same.txt").write_text("elsewhere")
    (left / "stable.txt").write_text("steady")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, left).status == "published"
        assert registry.ingest(workspace, right).status == "published"
    old.unlink()
    with Updated(config) as registry, registry.workspace() as workspace:
        report = registry.ingestion(workspace).sync(left, "default", dry_run=False)
        assert report.status == "published"
        assert report.changes and report.changes.modified == ["stable.txt"]
        result = search(registry, workspace, "elsewhere")
        assert result.candidates[0].route_ranks == {"dense": 1, "bm25": 1}
        assert {item.text for item in result.context} == {"elsewhere", "steady"}


def test_skipped_symlink_cannot_authorize_deletions_under_it(tmp_path: Path):
    config = profile(tmp_path)
    root = tmp_path / "source"
    child = root / "child"
    child.mkdir(parents=True)
    (child / "kept.txt").write_text("steady")
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, root).status == "published"
        outside = tmp_path / "outside"
        child.rename(outside)
        child.symlink_to(outside, target_is_directory=True)
        report = registry.ingestion(workspace).sync(root, "default", dry_run=False)
        assert report.changes and report.changes.skipped == ["child"]
        assert not report.changes.missing
        assert search(registry, workspace, "steady").context[0].text == "steady"


def test_failed_sync_does_not_retain_an_obsolete_parent_after_restart(tmp_path):
    config = profile(tmp_path)
    root = tmp_path / "docs"
    root.mkdir()
    source = root / "doc.txt"
    source.write_text("old")
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, root)
        (old,) = search(registry, workspace, "old").context
        source.write_bytes(b"\xff")
        failed = registry.ingestion(workspace).sync(root, "default", dry_run=False)
        assert failed.status == "failed"
        assert read_evidence(workspace, old.evidence_id, None) == old

    with Registry(config) as registry, registry.workspace() as workspace:
        for text in ("next", "latest"):
            source.write_text(text)
            assert registry.ingest(workspace, root).status == "published"
        gone = read_evidence(workspace, old.evidence_id, None)
        assert isinstance(gone, ContractError) and gone.code == "EVIDENCE_UNAVAILABLE"
