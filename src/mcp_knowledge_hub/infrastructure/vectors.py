from __future__ import annotations

import math
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from threading import RLock
from typing import TYPE_CHECKING

from ..contracts import EmbeddingVector
from ..contracts.storage import IndexBuild, VectorHit

if TYPE_CHECKING:
    from chromadb import Collection


class MemoryIndex:
    def __init__(self):
        self._vectors: dict[str, tuple[float, ...]] = {}

    def upsert(self, entries: Mapping[str, EmbeddingVector]) -> None:
        self._vectors.update((key, vector.values) for key, vector in entries.items())

    def search(self, query: EmbeddingVector, limit: int) -> tuple[VectorHit, ...]:
        hits = [
            VectorHit(chunk_id=key, score=math.sumprod(query.values, values))
            for key, values in self._vectors.items()
        ]
        return tuple(sorted(hits, key=lambda hit: -hit.score)[:limit])

    def inspect(self) -> tuple[str, ...]:
        return tuple(sorted(self._vectors))

    def delete(self, ids: Sequence[str]) -> None:
        for key in ids:
            self._vectors.pop(key, None)


class ChromaIndex:
    def __init__(self, collection: Collection):
        self._collection = collection

    def upsert(self, entries: Mapping[str, EmbeddingVector]) -> None:
        self._collection.upsert(
            ids=list(entries), embeddings=[list(v.values) for v in entries.values()]
        )

    def search(self, query: EmbeddingVector, limit: int) -> tuple[VectorHit, ...]:
        result = self._collection.query(
            query_embeddings=[list(query.values)],
            n_results=limit,
            include=["distances"],
        )
        distances = result["distances"]
        if distances is None:
            raise RuntimeError("Missing vector distances")
        return tuple(
            VectorHit(chunk_id=key, score=1 - distance)
            for key, distance in zip(result["ids"][0], distances[0], strict=True)
        )

    def inspect(self) -> tuple[str, ...]:
        return tuple(sorted(self._collection.get(include=[])["ids"]))

    def delete(self, ids: Sequence[str]) -> None:
        self._collection.delete(ids=list(ids))


class Writer:
    def __init__(self):
        self._pid = os.getpid()
        self._lock = RLock()
        self._closed = False

    @contextmanager
    def access(self) -> Iterator[None]:
        if os.getpid() != self._pid:
            raise RuntimeError("workspace belongs to another process")
        with self._lock:
            if self._closed:
                raise RuntimeError("workspace is closed")
            yield

    def close(self) -> None:
        with self._lock:
            self._closed = True


class VectorStore:
    def __init__(
        self, build: IndexBuild, index: MemoryIndex | ChromaIndex, writer: Writer
    ):
        self._writer = writer
        self._build = build
        self._index = index

    @property
    def build(self) -> IndexBuild:
        return self._build

    def _validate(self, vector: EmbeddingVector) -> None:
        if vector.space.dimension != self.build.space.dimension:
            raise ValueError(
                f"Vector dimension mismatch: expected {self.build.space.dimension}, got {vector.space.dimension}"
            )
        if vector.space != self.build.space:
            raise ValueError("Incompatible embedding space")

    def upsert(self, entries: Mapping[str, EmbeddingVector]) -> None:
        with self._writer.access():
            for vector in entries.values():
                self._validate(vector)
            if entries:
                self._index.upsert(entries)

    def search(self, query: EmbeddingVector, limit: int) -> tuple[VectorHit, ...]:
        with self._writer.access():
            self._validate(query)
            if limit <= 0:
                raise ValueError("Expected a positive limit")
            return self._index.search(query, limit)

    def inspect(self) -> tuple[str, ...]:
        with self._writer.access():
            return self._index.inspect()

    def delete(self, ids: Sequence[str]) -> None:
        with self._writer.access():
            if ids:
                self._index.delete(ids)
