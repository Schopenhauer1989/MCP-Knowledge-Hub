from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import portalocker

from ..contracts import EmbeddingSpace
from ..contracts.storage import DenseIndexRef
from .manifest import Manifest
from .vectors import ChromaIndex, MemoryIndex, VectorStore, Writer

if TYPE_CHECKING:
    from chromadb.api.client import Client


class Workspace:
    def __init__(
        self, manifest: sqlite3.Connection, client: Client | None, writer: Writer
    ):
        self._writer = writer
        self._client = client
        self._memory: dict[str, MemoryIndex] = {}
        self._manifest = manifest
        self.manifest = Manifest(manifest, writer)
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

    def create_index(
        self,
        collection_id: str,
        generation: str,
        build_fingerprint: str,
        space: EmbeddingSpace,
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
                return self._bind(build, create=True)

    def open_index(self, collection_id: str, generation: str) -> VectorStore:
        with self._writer.access():
            row = self._manifest.execute(
                """SELECT build_fingerprint, space, index_ref, published_at FROM dense_builds
                LEFT JOIN snapshots ON snapshots.generation = dense_builds.generation
                    AND json_extract(snapshots.build, '$.collection_id') = dense_builds.collection_id
                WHERE dense_builds.collection_id = ? AND dense_builds.generation = ?
                    AND (snapshots.generation IS NULL OR published_at IS NOT NULL)""",
                (collection_id, generation),
            ).fetchone()
            if row is None:
                raise KeyError("Unknown index generation")
            fingerprint, space, ref, published = row
            build = DenseIndexRef(
                collection_id=collection_id,
                generation=generation,
                build_fingerprint=fingerprint,
                space=EmbeddingSpace.model_validate_json(space),
                index_ref=ref,
            )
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
def _writer_lock(root: Path) -> Iterator[None]:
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
def open_workspace(root: Path | None, chroma_path: Path | None) -> Iterator[Workspace]:
    with ExitStack() as stack:
        if root is not None:
            stack.enter_context(_writer_lock(root))
        path = (
            root / "manifest.sqlite3"
            if root is not None and chroma_path is not None
            else ":memory:"
        )
        manifest = stack.enter_context(
            closing(sqlite3.connect(path, check_same_thread=False))
        )
        client = None
        if chroma_path is not None:
            stack.enter_context(_writer_lock(chroma_path))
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
        yield Workspace(manifest, client, writer)
