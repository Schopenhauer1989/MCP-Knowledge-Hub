from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import portalocker

from ..contracts import EmbeddingSpace
from ..contracts.storage import IndexBuild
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
            build = IndexBuild(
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
                if self._client is None:
                    self._memory[build.index_ref] = MemoryIndex()
                else:
                    self._client.create_collection(
                        name=build.index_ref,
                        embedding_function=None,
                        configuration={"hnsw": {"space": "cosine"}},
                    )
            return self.open_index(collection_id, generation)

    def open_index(self, collection_id: str, generation: str) -> VectorStore:
        with self._writer.access():
            row = self._manifest.execute(
                "SELECT build_fingerprint, space, index_ref FROM dense_builds WHERE collection_id = ? AND generation = ?",
                (collection_id, generation),
            ).fetchone()
            if row is None:
                raise KeyError("Unknown index generation")
            fingerprint, space, ref = row
            build = IndexBuild(
                collection_id=collection_id,
                generation=generation,
                build_fingerprint=fingerprint,
                space=EmbeddingSpace.model_validate_json(space),
                index_ref=ref,
            )
            if self._client is None:
                return VectorStore(build, self._memory[ref], self._writer)
            return VectorStore(
                build,
                ChromaIndex(
                    self._client.get_collection(name=ref, embedding_function=None)
                ),
                self._writer,
            )


@contextmanager
def open_workspace(root: Path | None, chroma_path: Path | None) -> Iterator[Workspace]:
    with ExitStack() as stack:
        if root is not None:
            root.mkdir(parents=True, exist_ok=True)
            try:
                stack.enter_context(
                    portalocker.Lock(root / ".writer.lock", fail_when_locked=True)
                )
            except portalocker.AlreadyLocked:
                raise BlockingIOError("workspace is busy") from None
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
            from chromadb.api.client import Client
            from chromadb.config import Settings

            client = stack.enter_context(
                Client(
                    settings=Settings(
                        is_persistent=True,
                        persist_directory=str(chroma_path),
                        anonymized_telemetry=False,
                    )
                )
            )
        writer = Writer()
        stack.callback(writer.close)
        yield Workspace(manifest, client, writer)
