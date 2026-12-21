import multiprocessing
import os
from multiprocessing.connection import Connection
from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import EmbeddingSpace, EmbeddingVector

PROFILE = Path(__file__).resolve().parents[1] / "examples/config/local.yaml"
SPACE = EmbeddingSpace(model="fixture", revision="1", preprocessing="none", dimension=2)
EAST = EmbeddingVector(space=SPACE, values=(1, 0))
NEAR = EmbeddingVector(space=SPACE, values=(0.8, 0.6))
WEST = EmbeddingVector(space=SPACE, values=(-1, 0))


def configured(root: Path, provider: str):
    return resolve_config(
        PROFILE,
        environ={},
        cli={
            "workspace": str(root),
            "providers": {"vector_store": {"embedded": {"provider": provider}}},
        },
    )


@pytest.mark.parametrize("provider", ["memory", "chroma"])
def test_search_ranks_chunk_ids_by_cosine_similarity(tmp_path: Path, provider: str):
    with (
        Registry(configured(tmp_path, provider)) as registry,
        registry.workspace() as workspace,
    ):
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
        assert index.search(EAST, limit=2) == ()
        index.upsert({"a": WEST, "b": NEAR, "c": EAST})
        hits = index.search(EAST, limit=2)
        assert [hit.chunk_id for hit in hits] == ["c", "b"]
        assert [hit.score for hit in hits] == pytest.approx([1, 0.8])
        assert [hit.chunk_id for hit in index.search(EAST, limit=10)] == ["c", "b", "a"]


@pytest.mark.parametrize("provider", ["memory", "chroma"])
def test_replace_and_delete_by_chunk_id(tmp_path: Path, provider: str):
    with (
        Registry(configured(tmp_path, provider)) as registry,
        registry.workspace() as workspace,
    ):
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
        index.upsert({"b": NEAR, "a": WEST})
        index.upsert({"a": EAST})
        assert index.inspect() == ("a", "b")
        assert index.search(EAST, limit=1)[0].chunk_id == "a"
        index.delete(["a"])
        assert index.inspect() == ("b",)
        assert [hit.chunk_id for hit in index.search(EAST, limit=2)] == ["b"]


@pytest.mark.parametrize("provider", ["memory", "chroma"])
def test_incompatible_space_rejected_before_any_mutation(tmp_path: Path, provider: str):
    with (
        Registry(configured(tmp_path, provider)) as registry,
        registry.workspace() as workspace,
    ):
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
        index.upsert({"a": EAST})
        wrong_size = EmbeddingVector(
            space=SPACE.model_copy(update={"dimension": 3}), values=(0, 1, 0)
        )
        wrong_model = EmbeddingVector(
            space=SPACE.model_copy(update={"revision": "2"}), values=(0, 1)
        )
        for vector, reason in [(wrong_size, "dimension.*2.*3"), (wrong_model, "space")]:
            with pytest.raises(ValueError, match=reason):
                index.upsert({"a": WEST, "b": vector})
            with pytest.raises(ValueError, match=reason):
                index.search(vector, limit=1)
        assert index.inspect() == ("a",)
        assert index.search(EAST, limit=1)[0].score == pytest.approx(1)


@pytest.mark.parametrize("provider", ["memory", "chroma"])
def test_manifest_isolates_generations_and_collections(tmp_path: Path, provider: str):
    with (
        Registry(configured(tmp_path, provider)) as registry,
        registry.workspace() as workspace,
    ):
        first = workspace.create_index("guide", "g1", "build-1", SPACE)
        first.upsert({"same": EAST})
        second = workspace.create_index("guide", "g2", "build-2", SPACE)
        second.upsert({"same": WEST})
        other = workspace.create_index("notes", "g1", "build-1", SPACE)
        other.upsert({"same": NEAR})
        assert len({index.build.index_ref for index in (first, second, other)}) == 3
        with pytest.raises(ValueError, match="already exists"):
            workspace.create_index("guide", "g1", "build-3", SPACE)
        for collection, generation, score in [
            ("guide", "g1", 1),
            ("guide", "g2", -1),
            ("notes", "g1", 0.8),
        ]:
            index = workspace.open_index(collection, generation)
            assert index.search(EAST, limit=1)[0].score == pytest.approx(score)


def test_persistent_workspace_reopens_from_manifest(tmp_path: Path):
    config = configured(tmp_path, "chroma")
    with Registry(config) as registry, registry.workspace() as workspace:
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
        index.upsert({"a": WEST, "b": EAST})
        workspace.create_index("guide", "g2", "build-2", SPACE).upsert({"a": EAST})
        saved = index.build

    with Registry(config) as registry, registry.workspace() as reopened:
        original = reopened.open_index("guide", "g1")
        assert original.build == saved
        assert original.build.build_fingerprint == "build-1"
        assert original.build.space == SPACE
        assert original.inspect() == ("a", "b")
        assert [hit.chunk_id for hit in original.search(EAST, limit=2)] == ["b", "a"]
        updated = reopened.open_index("guide", "g2")
        assert updated.build.build_fingerprint == "build-2"
        assert updated.search(EAST, limit=1)[0].score == pytest.approx(1)


def hold_workspace(root: Path, channel: Connection):
    with (
        Registry(configured(root, "chroma")) as registry,
        registry.workspace() as workspace,
    ):
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
        index.upsert({"owner": EAST})
        channel.send("ready")
        if channel.poll(30) and channel.recv() == "exit":
            os._exit(0)


def test_one_writer_across_processes_and_recovery_after_abrupt_exit(tmp_path: Path):
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    owner = ctx.Process(target=hold_workspace, args=(tmp_path, child))
    owner.start()
    child.close()
    try:
        assert parent.poll(30) and parent.recv() == "ready"
        for provider in ("memory", "chroma"):
            with (
                pytest.raises(BlockingIOError, match="workspace.*busy"),
                Registry(configured(alias, provider)) as registry,
                registry.workspace(),
            ):
                pytest.fail("second writer entered the workspace")
        parent.send("exit")
        owner.join(timeout=30)
        assert owner.exitcode == 0
    finally:
        parent.close()
        if owner.is_alive():
            owner.kill()
            owner.join()

    with (
        Registry(configured(alias, "chroma")) as registry,
        registry.workspace() as workspace,
    ):
        index = workspace.open_index("guide", "g1")
        assert index.inspect() == ("owner",)
        index.upsert({"next": WEST})
        assert index.inspect() == ("next", "owner")


@pytest.mark.parametrize("provider", ["memory", "chroma"])
def test_index_cannot_write_after_workspace_releases_ownership(
    tmp_path: Path, provider: str
):
    config = configured(tmp_path, provider)
    with Registry(config) as registry, registry.workspace() as workspace:
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
    with Registry(config) as registry, registry.workspace():
        with pytest.raises(RuntimeError, match="workspace.*closed"):
            index.upsert({"stale": EAST})
