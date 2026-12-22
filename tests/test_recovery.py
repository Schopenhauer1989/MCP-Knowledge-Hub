import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
import yaml

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry, build_tokenizer, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext, QueryResult
from tests.test_ingest_cache import profile, search
from tests.test_stdio import (
    configure,
    publish,
    stalled_trace_output,
    stdio,
    wait_for_active,
)


@pytest.mark.parametrize("cancel", [False, True])
def test_query_protects_retired_snapshot_until_return_or_cancel(tmp_path, cancel):
    config = profile(tmp_path)
    path = tmp_path / "guide.txt"
    path.write_text("first")
    cancellation = Event()
    with Registry(config) as registry, registry.workspace() as workspace:
        first = registry.ingest(workspace, path)
        (ref,) = search(registry, workspace, "first").context
        observed = []

        def republish(event):
            if event.stage == "root" and event.kind == "start":
                for text in ("second", "third"):
                    path.write_text(text)
                    updated = registry.ingest(workspace, path)
                    assert updated.status == "published"
                current = search(registry, workspace, "third")
                assert current.snapshot_id == updated.generation
                assert current.context[0].text == "third"
                assert current.candidates[0].route_ranks == {"dense": 1, "bm25": 1}
                assert read_evidence(workspace, ref.evidence_id, None) == ref
                denied = read_evidence(workspace, ref.evidence_id, [])
                assert (
                    isinstance(denied, ContractError) and denied.code == "ACCESS_DENIED"
                )
                observed.append(current.context[0])
                if cancel:
                    cancellation.set()

        result = registry.search(
            workspace, "first", "default", (republish,), cancellation=cancellation
        )
        (current,) = observed
        if cancel:
            assert isinstance(result, ContractError) and result.code == "CANCELLED"
        else:
            assert isinstance(result, QueryResult)
            assert result.snapshot_id == first.generation
            assert result.candidates[0].route_ranks == {"dense": 1, "bm25": 1}
            assert result.context == (ref,)
        workspace.collect()
        gone = read_evidence(workspace, ref.evidence_id, None)
        assert isinstance(gone, ContractError) and gone.code == "EVIDENCE_UNAVAILABLE"
        assert read_evidence(workspace, current.evidence_id, None) == current
        with pytest.raises(KeyError):
            workspace.open_index("default", first.generation)
        with pytest.raises((KeyError, FileNotFoundError)):
            workspace.sparse.open("default", first.generation, build_tokenizer(config))


def test_failed_cleanup_warns_without_rolling_back_and_retries_on_open(
    tmp_path, monkeypatch
):
    from chromadb.api.client import Client

    def unavailable(*args, **kwargs):
        raise OSError("private path")

    config = profile(tmp_path)
    path = tmp_path / "notes.txt"
    with Registry(config) as registry, registry.workspace() as workspace:
        path.write_text("expired")
        first = registry.ingest(workspace, path)
        path.write_text("parent")
        registry.ingest(workspace, path)
        path.write_text("latest")
        with monkeypatch.context() as patch:
            patch.setattr(Client, "delete_collection", unavailable)
            report = registry.ingest(workspace, path)
            assert report.status == "published" and report.error is None
            assert report.warnings == ("CLEANUP_FAILED",)
            assert (
                search(registry, workspace, "latest").snapshot_id == report.generation
            )
    with Registry(config) as registry, registry.workspace() as workspace:
        assert workspace.warnings == ()
        assert search(registry, workspace, "latest").snapshot_id == report.generation
        with pytest.raises(KeyError):
            workspace.open_index("default", first.generation)


def crash_ingest(stage, kind):
    import os

    def stop(event):
        if event.stage == stage and event.kind == kind:
            print(event.run_id, event.snapshot_id, flush=True)
            os._exit(71)

    config = resolve_config(Path("config.yaml"), environ={})
    with Registry(config) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, Path("notes.txt"), subscribers=(stop,))


@pytest.mark.parametrize(
    ("stage", "kind"),
    [
        ("upsert", "success"),
        ("sparse", "success"),
        ("publish", "start"),
        ("publish", "success"),
    ],
)
def test_crash_recovers_committed_manifest_twice(tmp_path, stage, kind):
    profile(tmp_path)
    file = tmp_path / "config.yaml"
    data = yaml.safe_load(file.read_text())
    data["features"]["mcp"] = True
    file.write_text(yaml.safe_dump(data))
    config = resolve_config(file, environ={})
    path = tmp_path / "notes.txt"
    with Registry(config) as registry, registry.workspace() as workspace:
        path.write_text("original")
        original = registry.ingest(workspace, path)
        path.write_text("baseline")
        old = registry.ingest(workspace, path)
        assert old.status == "published"
    path.write_text("replacement")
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
    run, generation = child.stdout.split()
    committed = (stage, kind) == ("publish", "success")
    expected = generation if committed else old.generation
    text = "replacement" if committed else "baseline"
    recovered = set()
    for _ in range(2):
        with Registry(config) as registry, registry.workspace() as workspace:
            manifest = workspace.manifest
            snapshot = manifest.active_snapshot("default")
            assert snapshot and snapshot.build.generation == expected
            (member,) = snapshot.members
            (chunk,) = member.chunk_set.chunks
            index = workspace.open_index("default", expected)
            assert index.inspect(ExecutionContext(trace_id="verify")) == (chunk.id,)
            sparse = workspace.sparse.open("default", expected, build_tokenizer(config))
            assert sparse.chunk_ids == {chunk.id}
            (checkpoint,) = manifest.checkpoints(run)
            if committed:
                assert manifest.drafts() == ()
                assert snapshot.run_id == run and snapshot.parent == old.generation
                assert checkpoint.status == "published"
                with pytest.raises(KeyError):
                    workspace.open_index("default", original.generation)
            else:
                (draft,) = manifest.drafts()
                assert draft.run_id == run and draft.build.generation == generation
                assert draft.parent == old.generation
                stored = workspace.recover_index(run)
                (staged_chunk,) = stored.inspect(ExecutionContext(trace_id="recover"))
                assert staged_chunk != chunk.id
                recovered.add(staged_chunk)
                assert len(recovered) == 1
                assert checkpoint.status == (
                    "loaded" if stage == "upsert" else "staged"
                )
                with pytest.raises(KeyError):
                    workspace.open_index("default", generation)
                with pytest.raises(KeyError):
                    workspace.sparse.open(
                        "default", generation, build_tokenizer(config)
                    )

    cli = json.loads(
        subprocess.check_output(
            ["knowledge-hub", "search", text], cwd=tmp_path, timeout=30
        )
    )
    assert cli["snapshot_id"] == expected
    assert cli["candidates"][0]["route_ranks"] == {"dense": 1, "bm25": 1}
    (hit,) = cli["context"]
    assert hit["text"] == text
    with stdio(tmp_path) as client:
        result = client.call("search_knowledge", query=text, collection="default")
        assert result["snapshot_id"] == expected and result["status"] == "success"
        (item,) = result["results"]
        assert item["text"] == text and item["evidence_id"] == hit["evidence_id"]
        back = client.call("get_chunk", collection="default", chunk_id=item["chunk_id"])
        assert back["document_version_id"] == hit["document_version_id"]


def test_snapshot_lease_does_not_grant_revoked_access(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="private")
    with stdio(tmp_path) as client, ThreadPoolExecutor() as executor:
        with stalled_trace_output(tmp_path):
            result = executor.submit(
                client.call,
                "search_knowledge",
                collection="demo",
                query="private",
                error="ACCESS_DENIED",
            )
            wait_for_active(tmp_path, 1)
            configure(tmp_path, allowed=())
        assert "results" not in result.result(timeout=20)
