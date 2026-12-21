import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from mcp_knowledge_hub.bootstrap import Registry, build_tokenizer, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext, TraceEvent
from mcp_knowledge_hub.infrastructure.workspace import Workspace
from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE

pytestmark = pytest.mark.ac04

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def source(tmp_path: Path) -> Path:
    root = tmp_path / "input"
    root.mkdir()
    shutil.copy(EXAMPLES / "corpus/guide.md", root)
    (root / "notes.txt").write_bytes(b"Cafe\xcc\x81\r\n")
    (tmp_path / "outside.txt").write_text("outside")
    (tmp_path / "config.yaml").write_text(DEFAULT_PROFILE)
    return root


def check_guide(workspace: Workspace, registry: Registry, generation: str):
    snapshot = workspace.manifest.active_snapshot("default")
    assert snapshot and snapshot.build.generation == generation
    (member,) = snapshot.members
    assert member.document.source_key == "guide.md"
    version = workspace.manifest.read_version(member.chunk_set.document_version_id)
    assert version.normalized_text == (EXAMPLES / "corpus/guide.md").read_text()
    chunks = member.chunk_set.chunks
    assert len(chunks) == 3
    for chunk in chunks:
        chunk.verify_source(version)
    connection = chunks[1]
    assert connection.retrieval_text == "演示服务使用手册\n" + connection.original_text
    context = ExecutionContext(trace_id="read")
    query = registry.embedding().embed_query(connection.retrieval_text, context)
    assert not isinstance(query, ContractError)
    index = workspace.open_index("default", generation)
    assert index.inspect(context) == tuple(sorted(c.id for c in chunks))
    (hit,) = index.search(query, context, limit=1)
    assert hit.chunk_id == connection.id
    assert hit.score == pytest.approx(1, abs=1e-5)
    return version


def test_ingest_selected_file_in_memory(source: Path, tmp_path: Path):
    config = resolve_config(
        tmp_path / "config.yaml", environ={}, cli={"workspace": str(tmp_path)}
    )
    with Registry(config) as registry, registry.workspace() as workspace:
        report = registry.ingest(workspace, source / "guide.md")
        assert report.status == "published"
        assert (report.loaded, report.split, report.encoded, report.written) == (
            1,
            3,
            3,
            3,
        )
        check_guide(workspace, registry, report.generation)


def local_profile(tmp_path: Path, *, model: Path | None = None, store: str = "chroma"):
    profile = tmp_path / "config.yaml"
    data = yaml.safe_load(profile.read_text())
    if model is not None:
        data.update(yaml.safe_load(model.read_text()))
    data["workspace"] = str(tmp_path / "workspace")
    data["providers"]["vector_store"][data["active"]["vector_store"]]["provider"] = (
        store
    )
    data["retrieval"] = {
        "routes": [{"provider": "dense", "top_k": 30, "timeout_ms": 3000}]
    }
    profile.write_text(yaml.safe_dump(data))
    return resolve_config(profile, environ={})


def cli(source: Path, cwd: Path, expected: int = 0):
    result = subprocess.run(
        [
            Path(sys.executable).with_name(
                "knowledge-hub" + Path(sys.executable).suffix
            ),
            "ingest",
            source,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected, result
    return json.loads(result.stdout)


def test_cli_publishes_and_reopens_chroma(source: Path, tmp_path: Path):
    config = local_profile(tmp_path)
    report = cli(source / "guide.md", tmp_path)
    assert report["status"] == "published"
    with Registry(config) as registry, registry.workspace() as workspace:
        check_guide(workspace, registry, report["generation"])


@pytest.mark.parametrize("store", ["memory", "chroma"])
def test_offline_bge_guide_and_txt_budget(
    tmp_path: Path, source: Path, store: str, local_model: Path
):
    config = local_profile(tmp_path, model=local_model, store=store)
    assert not (
        config.allow_network or config.features.generation or config.features.agent
    )
    guide = source / "guide.md"
    result = cli(guide, tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        generation = result["generation"]
        if store == "memory":
            generation = registry.ingest(workspace, guide).generation
        check_guide(workspace, registry, generation)
    notes = source / "notes.txt"
    notes.write_text("中" * 511)
    report = cli(notes, tmp_path)
    assert report["split"] == report["encoded"] == report["written"] == 2
    if store == "chroma":
        with Registry(config) as registry, registry.workspace() as workspace:
            current = workspace.manifest.active_snapshot("default")
            assert current and current.parent == generation
            assert current.run_id == report["run_id"]
            assert report["copied"] == 3
            assert len(current.members) == 2


def workspace_events(root: str):
    return [
        json.loads(line)
        for line in (Path(root) / "events.jsonl").read_text().splitlines()
    ]


def test_directory_tracks_each_version_through_publication(
    source: Path, tmp_path: Path
):
    config = local_profile(tmp_path)
    (source / "skip.bin").write_bytes(b"ignored")
    report = cli(source, tmp_path)
    assert (
        report["loaded"],
        report["split"],
        report["encoded"],
        report["written"],
    ) == (2, 4, 4, 4)
    events = workspace_events(config.workspace)
    (skipped,) = [e for e in events if e["kind"] == "skipped"]
    assert skipped["ingest"]["reason"] == "unsupported_format"
    with Registry(config) as registry, registry.workspace() as workspace:
        manifest = workspace.manifest
        snapshot = manifest.active_snapshot("default")
        assert snapshot and len(snapshot.members) == 2
        checkpoints = manifest.checkpoints(report["run_id"])
        assert len({cp.trace_id for cp in checkpoints}) == len(checkpoints) == 2
        versions = {
            m.document.id: m.chunk_set.document_version_id for m in snapshot.members
        }
        for cp in checkpoints:
            assert cp.status == "published"
            assert cp.version_id and cp.version_id == versions[cp.document_id]
            trace = [event for event in events if event["trace_id"] == cp.trace_id]
            assert all(
                event["run_id"] == report["run_id"]
                and event["snapshot_id"] == snapshot.build.generation
                for event in trace
            )
            assert [event["seq"] for event in trace] == list(range(1, len(trace) + 1))
            assert "staged" in [event["kind"] for event in trace]
            assert trace[-1]["kind"] == "published"
            progress = trace[-1]["ingest"]
            assert (progress["document_id"], progress["version_id"]) == (
                cp.document_id,
                cp.version_id,
            )
            key = next(
                m.document.source_key
                for m in snapshot.members
                if m.document.id == cp.document_id
            )
            expected = {"notes.txt": 1, "guide.md": 3}[key]
            assert (
                progress["chunks"]
                == progress["written"]
                == progress["encoded"]
                == expected
            )
        texts = [manifest.read_version(v).normalized_text for v in versions.values()]
        assert "Café\n" in texts


def test_write_failure_keeps_staged_checkpoints_and_old_hits(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    from chromadb import Collection

    from mcp_knowledge_hub.interfaces.cli import main

    config = local_profile(tmp_path)
    original = cli(source / "guide.md", tmp_path)
    (source / "guide.md").write_text("private-new-body")
    upsert = Collection.upsert

    def fail_txt(self: Collection, **kwargs):
        if len(kwargs["ids"]) == 1 and failed_after_first:
            raise OSError("private-store-error")
        upsert(self, **kwargs)
        failed_after_first.append(True)

    failed_after_first: list[bool] = []
    monkeypatch.setattr(Collection, "upsert", fail_txt)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["knowledge-hub", "ingest", str(source)])
    assert main() == 1
    output = capsys.readouterr().out
    report = json.loads(output)
    assert report["status"] == "failed" and report["error"]["stage"] == "upsert"
    assert report["written"] == 1 and report["encoded"] == 2
    events = workspace_events(config.workspace)
    assert "private-" not in output + json.dumps(events)
    with Registry(config) as registry, registry.workspace() as workspace:
        check_guide(workspace, registry, original["generation"])
        checkpoints = workspace.manifest.checkpoints(report["run_id"])
        assert sorted(cp.status for cp in checkpoints) == ["failed", "staged"]
        for cp in checkpoints:
            assert cp.version_id
            with pytest.raises(KeyError):
                workspace.manifest.read_version(cp.version_id)
            trace = [e for e in events if e["trace_id"] == cp.trace_id]
            assert trace[-1]["kind"] == "failed"
            assert "published" not in {e["kind"] for e in trace}
        with pytest.raises(KeyError):
            workspace.open_index("default", report["generation"])


def test_sibling_draft_cannot_replace_newer_publication(source: Path, tmp_path: Path):
    config = local_profile(tmp_path, store="memory")
    with Registry(config) as registry, registry.workspace() as workspace:
        winners: list[str] = []
        visible = []

        def publish_sibling(event: TraceEvent):
            if event.kind == "staged":
                visible.append(workspace.manifest.active_snapshot("default"))
                winner = registry.ingest(workspace, source / "guide.md")
                winners.append(winner.generation)

        loser = registry.ingest(
            workspace, source / "notes.txt", subscribers=(publish_sibling,)
        )
        assert visible == [None]
        assert loser.error and loser.error.code == "PARENT_CONFLICT"
        assert loser.error.stage == "publish"
        (winner,) = winners
        check_guide(workspace, registry, winner)


@pytest.mark.parametrize("damage", ["missing", "wrong_id", "dimension", "fingerprint"])
def test_readback_must_match_before_publish(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
):
    from chromadb import Collection

    config = local_profile(tmp_path)
    upsert = Collection.upsert

    def corrupt(self: Collection, *, ids, embeddings):
        if damage == "missing":
            return
        if damage == "wrong_id":
            ids[0] = "unexpected"
        if damage == "dimension":
            embeddings = [row[:-1] for row in embeddings]
        if damage == "fingerprint":
            self.modify(metadata={"build_fingerprint": "foreign"})
        upsert(self, ids=ids, embeddings=embeddings)

    monkeypatch.setattr(Collection, "upsert", corrupt)
    with Registry(config) as registry, registry.workspace() as workspace:
        report = registry.ingest(workspace, source / "guide.md")
        assert report.error and report.error.stage == "validate"
        assert workspace.manifest.active_snapshot("default") is None


@pytest.mark.parametrize("store", ["memory", "chroma"])
def test_ingest_replaces_only_selected_document_and_preserves_old_version(
    source: Path, tmp_path: Path, store: str
):
    config = local_profile(tmp_path, store=store)
    with Registry(config) as registry, registry.workspace() as workspace:
        first = registry.ingest(workspace, source)
        snapshot = workspace.manifest.active_snapshot("default")
        assert snapshot
        guide, notes = sorted(snapshot.members, key=lambda m: m.document.source_key)
        (source / "guide.md").unlink()
        txt = source / "notes.txt"
        txt.write_text("updated")
        second = registry.ingest(workspace, txt)
        assert second.status == "published" and second.loaded == second.encoded == 1
        current = workspace.manifest.active_snapshot("default")
        assert current and guide in current.members
        (replacement,) = [m for m in current.members if m.document == notes.document]
        assert (
            workspace.manifest.read_version(
                replacement.chunk_set.document_version_id
            ).normalized_text
            == "updated"
        )
        assert (
            workspace.manifest.read_version(
                notes.chunk_set.document_version_id
            ).normalized_text
            == "Café\n"
        )
        context = ExecutionContext(trace_id="read")
        for report, member in [(first, notes), (second, replacement)]:
            index = workspace.open_index("default", report.generation)
            assert set(index.inspect(context)) == {
                c.id for c in guide.chunk_set.chunks + member.chunk_set.chunks
            }


def test_ingest_publishes_both_configured_routes_together(source: Path, tmp_path: Path):
    local_profile(tmp_path)
    profile = tmp_path / "config.yaml"
    data = yaml.safe_load(profile.read_text())
    data["retrieval"]["routes"].append(
        {"provider": "bm25", "top_k": 20, "timeout_ms": 2000}
    )
    profile.write_text(yaml.safe_dump(data))
    report = cli(source, tmp_path)
    config = resolve_config(profile, environ={})
    with Registry(config) as registry, registry.workspace() as workspace:
        snapshot = workspace.manifest.active_snapshot("default")
        assert snapshot and snapshot.build.generation == report["generation"]
        assert snapshot.build.build_fingerprint == registry.embedding().space.id
        assert snapshot.sparse_fingerprint == build_tokenizer(config).fingerprint
        ids = {c.id for m in snapshot.members for c in m.chunk_set.chunks}
        assert len(ids) == 4
        dense = workspace.open_index("default", report["generation"])
        assert set(dense.inspect(ExecutionContext(trace_id="check"))) == ids
        sparse = workspace.sparse.open(
            "default", report["generation"], build_tokenizer(config)
        )
        assert sparse.chunk_ids == ids


def test_failed_input_is_diagnosed_and_batch_trace_has_terminal_state(
    source: Path, tmp_path: Path
):
    config = local_profile(tmp_path, store="memory")
    (source / "bad.txt").write_bytes(b"\xff")
    (source / "escape.txt").symlink_to(tmp_path / "outside.txt")
    report = cli(source, tmp_path, 1)
    assert report["loaded"] == 2
    assert report["error"]["stage"] == "load"
    assert report["error"]["code"] == "INVALID_ENCODING"
    events = workspace_events(config.workspace)
    batch = [e for e in events if e["trace_id"] == report["trace_id"]]
    assert batch[-1]["kind"] == "failed"
    assert all(e["run_id"] == report["run_id"] for e in batch)


def test_unavailable_tokenizer_reports_model_preparation(source: Path, tmp_path: Path):
    local_profile(tmp_path, model=EXAMPLES / "config/local.yaml", store="memory")
    profile = tmp_path / "config.yaml"
    data = yaml.safe_load(profile.read_text())
    data["providers"]["embedding"]["bge_local"]["path"] = str(tmp_path / "empty")
    profile.write_text(yaml.safe_dump(data))
    error = cli(source / "guide.md", tmp_path, 1)["error"]
    assert error["code"] == "MODEL_UNAVAILABLE"
    assert "prepare-model" in error["safe_message"]


def test_ingest_rejects_stale_parent_vectors(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from chromadb import Collection

    config = local_profile(tmp_path)
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source / "guide.md")
        old = workspace.manifest.active_snapshot("default")
        assert old
        metadata = Collection.metadata

        def stale(collection: Collection):
            if collection.name == old.build.index_ref:
                return {"build_fingerprint": "foreign"}
            return metadata.__get__(collection)

        monkeypatch.setattr(Collection, "metadata", property(stale))
        result = registry.ingest(workspace, source / "notes.txt")
        assert result.error and result.error.stage == "copy"
        assert workspace.manifest.active_snapshot("default") == old
