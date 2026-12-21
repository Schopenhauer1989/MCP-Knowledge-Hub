from __future__ import annotations

import math
import os
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from itertools import batched
from threading import RLock
from typing import TYPE_CHECKING

from ..contracts import ContractError, EmbeddingVector, ExecutionContext
from ..contracts.storage import DenseIndexRef, VectorHit, VectorStoreError

if TYPE_CHECKING:
    from chromadb import Collection


class MemoryIndex:
    def __init__(self, fingerprint: str):
        self.fingerprint = fingerprint
        self._vectors: dict[str, tuple[float, ...]] = {}

    def read(self, ids: Sequence[str]) -> dict[str, tuple[float, ...]]:
        return {key: self._vectors[key] for key in ids}

    def count(self) -> int:
        return len(self._vectors)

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

    @property
    def fingerprint(self) -> str:
        return str((self._collection.metadata or {}).get("build_fingerprint", ""))

    def count(self) -> int:
        return self._collection.count()

    def read(self, ids: Sequence[str]) -> dict[str, tuple[float, ...]]:
        result = self._collection.get(ids=list(ids), include=["embeddings"])
        values = result["embeddings"]
        if values is None:
            raise RuntimeError("Missing embeddings")
        return {key: tuple(row) for key, row in zip(result["ids"], values, strict=True)}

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
        self, build: DenseIndexRef, index: MemoryIndex | ChromaIndex, writer: Writer
    ):
        self._writer = writer
        self._build = build
        self._index = index
        self._sealed = False

    def seal(self) -> None:
        self._sealed = True

    @property
    def build(self) -> DenseIndexRef:
        return self._build

    @contextmanager
    def _operation(
        self,
        context: ExecutionContext,
        stage: str,
        vectors: Iterable[EmbeddingVector] = (),
    ) -> Iterator[None]:
        def failure(code: str, message: str) -> VectorStoreError:
            return VectorStoreError(
                ContractError(
                    code=code,
                    stage=stage,
                    trace_id=context.trace_id,
                    retryable=False,
                    safe_message=message,
                )
            )

        with self._writer.access():
            if self._sealed and stage in {"upsert", "delete", "copy"}:
                raise failure("READ_ONLY", "Published index is immutable")
            if context.cancellation.is_set():
                raise failure("CANCELLED", "Execution cancelled")
            expected = self.build.space.dimension
            for vector in vectors:
                actual = len(vector.values)
                if actual != expected or vector.space.dimension != expected:
                    raise failure(
                        "DIMENSION_MISMATCH",
                        f"Vector dimension mismatch: expected {expected}, got {actual}",
                    )
                if vector.space != self.build.space:
                    raise failure("SPACE_MISMATCH", "Incompatible embedding space")
            try:
                yield
            except Exception:
                raise failure(
                    "STORE_FAILURE", "Vector store operation failed"
                ) from None

    def copy_from(
        self, source: VectorStore, ids: Sequence[str], context: ExecutionContext
    ) -> None:
        with self._operation(context, "copy"):
            if source.build.space != self.build.space:
                raise ValueError("Incompatible parent index")
            for batch in batched(ids, 512, strict=False):
                rows = source._index.read(batch)
                entries = {
                    key: EmbeddingVector(space=self.build.space, values=rows[key])
                    for key in batch
                }
                self._index.upsert(entries)

    def validate(self, expected: Sequence[str], context: ExecutionContext) -> None:
        with self._operation(context, "validate"):
            if self._index.fingerprint != self.build.build_fingerprint:
                raise ValueError("Build fingerprint mismatch")
            if (
                not expected
                or self._index.count() != len(expected)
                or len(set(expected)) != len(expected)
            ):
                raise ValueError("Index count mismatch")
            for batch in batched(expected, 512, strict=False):
                rows = self._index.read(batch)
                if rows.keys() != set(batch):
                    raise ValueError("Chunk ID mismatch")
                for row in rows.values():
                    EmbeddingVector(space=self.build.space, values=row)

    def upsert(
        self, entries: Mapping[str, EmbeddingVector], context: ExecutionContext
    ) -> None:
        with self._operation(context, "upsert", entries.values()):
            if entries:
                self._index.upsert(entries)

    def search(
        self, query: EmbeddingVector, context: ExecutionContext, *, limit: int
    ) -> tuple[VectorHit, ...]:
        if limit <= 0:
            raise ValueError("Expected a positive limit")
        with self._operation(context, "search", (query,)):
            return self._index.search(query, limit)

    def inspect(self, context: ExecutionContext) -> tuple[str, ...]:
        with self._operation(context, "inspect"):
            return self._index.inspect()

    def delete(self, ids: Sequence[str], context: ExecutionContext) -> None:
        with self._operation(context, "delete"):
            if ids:
                self._index.delete(
                    (ids,) if isinstance(ids, str) else tuple(dict.fromkeys(ids))
                )
