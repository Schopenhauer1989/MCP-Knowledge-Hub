from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import portalocker

from ..contracts import EmbeddingSpace, ExecutionContext
from ..contracts.storage import DenseIndexRef
from .feedback import FeedbackStore
from .manifest import Manifest
from .vectors import ChromaIndex, MemoryIndex, VectorStore, Writer

if TYPE_CHECKING:
    from chromadb.api.client import Client


class Workspace:
    def __init__(
        self,
        manifest: sqlite3.Connection,
        client: Client | None,
        writer: Writer,
        root: Path | None,
        forget: Callable[[dict[str, str]], None] | None = None,
        *,
        inspect_only: bool = False,
    ):
        self._forget = forget
        self._root = root
        self._feedback_path = root / "feedback.sqlite3" if root else None
        self._writer = writer
        self._client = client
        self._memory: dict[str, MemoryIndex] = {}
        self._manifest = manifest
        self.manifest = Manifest(
            manifest,
            writer,
            root if client is not None else None,
            inspect_only=inspect_only,
            feedback_path=self._feedback_path,
        )
        self.sparse = self.manifest.sparse
        self.warnings: tuple[str, ...] = ()
        if inspect_only:
            return
        manifest.execute("""
            CREATE TABLE IF NOT EXISTS dense_builds (
                collection_id TEXT NOT NULL,
                generation TEXT NOT NULL,
                build_fingerprint TEXT NOT NULL,
                space TEXT NOT NULL,
                index_ref TEXT NOT NULL UNIQUE,
                PRIMARY KEY (collection_id, generation)
            )
        """)

        self.collect()

    @contextmanager
    def feedback(self) -> Iterator[FeedbackStore]:
        path = self._feedback_path
        if path is None:
            raise ValueError("Feedback requires a local workspace")
        if path.is_symlink():
            raise PermissionError
        with self._writer.access(), closing(sqlite3.connect(path)) as db, db:
            yield FeedbackStore(db)

    def lease(self):
        return self._writer.read()

    def collect(self) -> None:
        if self._forget and self._root:
            try:
                self.manifest.clean_traces(self._root, self._forget)
            except Exception:
                with suppress(Exception):
                    logging.getLogger(__name__).warning("trace cleanup failed")
        try:
            self.manifest.collect(self._delete_vectors)
        except Exception:
            self.warnings = ("CLEANUP_FAILED",)
            logging.getLogger("knowledge_hub.runtime").warning("CLEANUP_FAILED")
        else:
            self.warnings = ()

    def _delete_vectors(self, ref: str) -> None:
        if self._client is None:
            self._memory.pop(ref, None)
        else:
            from chromadb.errors import NotFoundError

            try:
                self._client.delete_collection(ref)
            except NotFoundError:
                pass

    def create_index(
        self,
        collection_id: str,
        generation: str,
        build_fingerprint: str,
        space: EmbeddingSpace,
        *,
        run_id: str | None = None,
        parent: str | None = None,
    ) -> VectorStore:
        with self._writer.access():
            build = DenseIndexRef(
                collection_id=collection_id,
                generation=generation,
                build_fingerprint=build_fingerprint,
                space=space,
                index_ref=uuid4().hex,
            )
            with self._manifest:
                if self.manifest.shares_dense(generation):
                    raise ValueError("Index generation already exists")
                try:
                    self._manifest.execute(
                        "INSERT INTO dense_builds VALUES (?, ?, ?, ?, ?)",
                        (
                            collection_id,
                            generation,
                            build_fingerprint,
                            space.model_dump_json(),
                            build.index_ref,
                        ),
                    )
                except sqlite3.IntegrityError:
                    raise ValueError("Index generation already exists") from None
                if run_id is not None:
                    self._manifest.execute(
                        "INSERT INTO snapshots(run_id, generation, collection_id, parent) VALUES(?, ?, ?, ?)",
                        (run_id, generation, collection_id, parent),
                    )
                return self._bind(build, create=True)

    def reuse_index(
        self, run_id: str, generation: str, parent: DenseIndexRef
    ) -> VectorStore:
        with self._writer.access():
            self.manifest.reuse_dense(run_id, generation, parent)
            index = self._bind(
                parent.model_copy(update={"generation": generation}), create=False
            )
            index.seal()
            return index

    def resume_index(
        self, run_id: str, context: ExecutionContext
    ) -> tuple[VectorStore, bool] | None:
        with self._writer.access():
            if not self._manifest.execute(
                "SELECT 1 FROM open_drafts WHERE run_id = ?", (run_id,)
            ).fetchone():
                return None
            build = self.manifest.draft_build(run_id)
            index = self._bind(build, create=False)
            members = self.manifest.resume_members(run_id)
            if self.manifest.shares_dense(build.generation):
                index.seal()
                return index, True
            staged = {c.id for m in members for c in m.chunk_set.chunks}
            uncommitted = set(index.inspect(context)) - staged
            if uncommitted:
                index.delete(tuple(uncommitted), context)
            return index, False

    def recover_index(self, run_id: str) -> VectorStore:
        with self.lease():
            index = self._bind(self.manifest.draft_build(run_id), create=False)
            index.seal()
            return index

    def open_index(self, collection_id: str, generation: str) -> VectorStore:
        with self._writer.read():
            build, published = self.manifest.build(collection_id, generation)
            index = self._bind(build, create=False)
            if published:
                index.seal()
            return index

    def _bind(self, build: DenseIndexRef, *, create: bool) -> VectorStore:
        ref = build.index_ref
        if self._client is None:
            if create:
                self._memory[ref] = MemoryIndex(build.build_fingerprint)
            return VectorStore(build, self._memory[ref], self._writer)

        if create:
            collection = self._client.create_collection(
                name=ref,
                metadata={"build_fingerprint": build.build_fingerprint},
                embedding_function=None,
                configuration={"hnsw": {"space": "cosine"}},
            )
        else:
            collection = self._client.get_collection(name=ref, embedding_function=None)
        return VectorStore(build, ChromaIndex(collection), self._writer)


@contextmanager
def writer_lock(root: Path) -> Iterator[None]:
    root.mkdir(parents=True, exist_ok=True)
    owner = os.getpid()
    with (root / ".writer.lock").open("a+b") as handle:
        try:
            portalocker.lock(handle, portalocker.LOCK_EX | portalocker.LOCK_NB)
        except portalocker.AlreadyLocked:
            raise BlockingIOError("workspace is busy") from None
        try:
            yield
        finally:
            if os.getpid() == owner:
                portalocker.unlock(handle)


@contextmanager
def open_workspace(
    root: Path | None,
    chroma_path: Path | None,
    *,
    forget: Callable[[dict[str, str]], None] | None = None,
    inspect_only: bool = False,
) -> Iterator[Workspace]:
    with ExitStack() as stack:
        if inspect_only and (
            root is None
            or chroma_path is None
            or not (chroma_path / "chroma.sqlite3").is_file()
        ):
            raise ValueError("Missing persistent index")
        if root is not None:
            stack.enter_context(writer_lock(root))
        path = (
            root / "manifest.sqlite3"
            if root is not None and chroma_path is not None
            else ":memory:"
        )
        manifest = stack.enter_context(
            closing(
                sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
                if inspect_only
                else sqlite3.connect(path, check_same_thread=False)
            )
        )
        client = None
        if chroma_path is not None:
            stack.enter_context(writer_lock(chroma_path))
            from chromadb.api.client import Client
            from chromadb.config import Settings

            client = stack.enter_context(
                Client(
                    settings=Settings(
                        chroma_api_impl="chromadb.api.rust.RustBindingsAPI",
                        is_persistent=True,
                        persist_directory=str(chroma_path),
                        anonymized_telemetry=False,
                    )
                )
            )
        writer = Writer()
        stack.callback(writer.close)
        yield Workspace(
            manifest, client, writer, root, forget, inspect_only=inspect_only
        )
