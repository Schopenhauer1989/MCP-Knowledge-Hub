import multiprocessing
import os
from collections.abc import Iterator
from multiprocessing.connection import Connection
from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, Registry, resolve_config
from mcp_knowledge_hub.contracts import (
    EmbeddingSpace,
    EmbeddingVector,
    ExecutionContext,
)
from mcp_knowledge_hub.contracts.storage import VectorStoreError
from mcp_knowledge_hub.infrastructure.vectors import VectorStore
from mcp_knowledge_hub.infrastructure.workspace import Workspace

pytestmark = pytest.mark.ac04

CTX = ExecutionContext(trace_id="ac04")
PROFILE = Path(__file__).resolve().parents[1] / "examples/config/local.yaml"
SPACE = EmbeddingSpace(model="fixture", revision="1", preprocessing="none", dimension=2)
EAST = EmbeddingVector(space=SPACE, values=(1, 0))
NEAR = EmbeddingVector(space=SPACE, values=(0.8, 0.6))
WEST = EmbeddingVector(space=SPACE, values=(-1, 0))


def configured(root: Path, provider: str, path: str = "indexes/chroma"):
    return resolve_config(
        PROFILE,
        environ={},
        cli={
            "workspace": str(root),
            "providers": {
                "vector_store": {"embedded": {"provider": provider, "path": path}}
            },
        },
    )


@pytest.fixture(params=["memory", "chroma"])
def workspace(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Workspace]:
    with (
        Registry(configured(tmp_path, request.param)) as registry,
        registry.workspace() as current,
    ):
        yield current


@pytest.fixture
def index(workspace: Workspace) -> VectorStore:
    return workspace.create_index("guide", "g1", "build-1", SPACE)


def test_search_ranks_chunk_ids_by_cosine_similarity(index: VectorStore):
    assert index.search(EAST, CTX, limit=2) == ()
    index.upsert({"a": WEST, "b": NEAR, "c": EAST}, CTX)
    hits = index.search(EAST, CTX, limit=2)
    assert [hit.chunk_id for hit in hits] == ["c", "b"]
    assert [hit.score for hit in hits] == pytest.approx([1, 0.8])
    assert [hit.chunk_id for hit in index.search(EAST, CTX, limit=10)] == [
        "c",
        "b",
        "a",
    ]


def test_replace_and_delete_by_chunk_id(index: VectorStore):
    index.upsert({"b": NEAR, "a": WEST}, CTX)
    index.upsert({"a": EAST}, CTX)
    assert index.inspect(CTX) == ("a", "b")
    assert index.search(EAST, CTX, limit=1)[0].chunk_id == "a"
    index.delete(["a", "a"], CTX)
    index.delete("absent", CTX)
    assert index.inspect(CTX) == ("b",)
    assert [hit.chunk_id for hit in index.search(EAST, CTX, limit=2)] == ["b"]


def test_incompatible_space_rejected_before_any_mutation(index: VectorStore):
    index.upsert({"a": EAST}, CTX)
    wrong_size = EmbeddingVector(
        space=SPACE.model_copy(update={"dimension": 3}), values=(0, 1, 0)
    )
    wrong_model = EmbeddingVector(
        space=SPACE.model_copy(update={"revision": "2"}), values=(0, 1)
    )
    for vector, reason in [(wrong_size, "dimension.*2.*3"), (wrong_model, "space")]:
        with pytest.raises(VectorStoreError, match=reason):
            index.upsert({"a": WEST, "b": vector}, CTX)
        with pytest.raises(VectorStoreError, match=reason):
            index.search(vector, CTX, limit=1)
    assert index.inspect(CTX) == ("a",)
    assert index.search(EAST, CTX, limit=1)[0].score == pytest.approx(1)


def test_manifest_isolates_generations_and_collections(workspace: Workspace):
    first = workspace.create_index("guide", "g1", "build-1", SPACE)
    first.upsert({"same": EAST}, CTX)
    second = workspace.create_index("guide", "g2", "build-2", SPACE)
    second.upsert({"same": WEST}, CTX)
    other = workspace.create_index("notes", "g1", "build-1", SPACE)
    other.upsert({"same": NEAR}, CTX)
    assert len({index.build.index_ref for index in (first, second, other)}) == 3
    with pytest.raises(ValueError, match="already exists"):
        workspace.create_index("guide", "g1", "build-3", SPACE)
    for collection, generation, score in [
        ("guide", "g1", 1),
        ("guide", "g2", -1),
        ("notes", "g1", 0.8),
    ]:
        index = workspace.open_index(collection, generation)
        assert index.search(EAST, CTX, limit=1)[0].score == pytest.approx(score)


def test_persistent_workspace_reopens_from_manifest(tmp_path: Path):
    config = configured(tmp_path, "chroma")
    with Registry(config) as registry, registry.workspace() as workspace:
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
        index.upsert({"a": WEST, "b": EAST}, CTX)
        workspace.create_index("guide", "g2", "build-2", SPACE).upsert({"a": EAST}, CTX)
        saved = index.build

    with Registry(config) as registry, registry.workspace() as reopened:
        original = reopened.open_index("guide", "g1")
        assert original.build == saved
        assert original.build.build_fingerprint == "build-1"
        assert original.build.space == SPACE
        assert original.inspect(CTX) == ("a", "b")
        assert [hit.chunk_id for hit in original.search(EAST, CTX, limit=2)] == [
            "b",
            "a",
        ]
        updated = reopened.open_index("guide", "g2")
        assert updated.build.build_fingerprint == "build-2"
        assert updated.search(EAST, CTX, limit=1)[0].score == pytest.approx(1)


def hold_workspace(root: Path, channel: Connection):
    with (
        Registry(configured(root, "chroma")) as registry,
        registry.workspace() as workspace,
    ):
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
        index.upsert({"owner": EAST}, CTX)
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
        assert index.inspect(CTX) == ("owner",)
        index.upsert({"next": WEST}, CTX)
        assert index.inspect(CTX) == ("next", "owner")


@pytest.mark.parametrize("provider", ["memory", "chroma"])
def test_index_cannot_write_after_workspace_releases_ownership(
    tmp_path: Path, provider: str
):
    config = configured(tmp_path, provider)
    with Registry(config) as registry, registry.workspace() as workspace:
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
    with Registry(config) as registry, registry.workspace():
        with pytest.raises(RuntimeError, match="workspace.*closed"):
            index.upsert({"stale": EAST}, CTX)


def verify_forked_workspace(root: Path):
    config = configured(root, "memory")
    with Registry(config) as registry, registry.workspace() as workspace:
        index = workspace.create_index("guide", "g1", "build-1", SPACE)
        pid = os.fork()
        if pid:
            assert os.waitpid(pid, 0)[1] == 0
            with (
                pytest.raises(BlockingIOError, match="workspace.*busy"),
                registry.workspace(),
            ):
                pytest.fail("child released the owner's workspace")
            index.upsert({"owner": EAST}, CTX)
    if not pid:
        os._exit(0)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
def test_child_leaving_workspace_does_not_release_parent_ownership(tmp_path: Path):
    owner = multiprocessing.get_context("spawn").Process(
        target=verify_forked_workspace, args=(tmp_path,)
    )
    owner.start()
    owner.join(timeout=30)
    if owner.is_alive():
        owner.kill()
        owner.join()
    assert owner.exitcode == 0


def test_workspaces_cannot_share_a_persistent_index_directory(tmp_path: Path):
    root = tmp_path / "owner"
    root.mkdir()
    nested = root / "indexes"
    outside = tmp_path / "other"
    with Registry(configured(root, "chroma")) as registry, registry.workspace():
        with (
            pytest.raises(BlockingIOError),
            Registry(configured(nested, "chroma", "chroma")) as other,
            other.workspace(),
        ):
            pytest.fail("two workspaces opened the same Chroma directory")
        with (
            pytest.raises(ConfigError, match="providers.vector_store.embedded.path"),
            Registry(configured(outside, "chroma", "../owner/indexes/chroma")) as other,
            other.workspace(),
        ):
            pytest.fail("workspace opened an external index directory")


def test_cancelled_write_reports_the_request_and_leaves_index_empty(index: VectorStore):
    cancelled = ExecutionContext(trace_id="cancelled-write")
    cancelled.cancellation.set()
    with pytest.raises(VectorStoreError) as exc:
        index.upsert({"a": EAST}, cancelled)
    assert exc.value.error.code == "CANCELLED"
    assert exc.value.error.stage == "upsert"
    assert exc.value.error.trace_id == "cancelled-write"
    assert index.inspect(ExecutionContext(trace_id="inspect")) == ()
