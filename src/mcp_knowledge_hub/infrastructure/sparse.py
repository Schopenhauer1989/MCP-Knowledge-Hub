import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..contracts import Candidate, Chunk
from ..core.bm25 import InvertedIndex, Tokenizer
from .vectors import Writer


@dataclass(frozen=True)
class SparseIndex:
    _index: InvertedIndex
    _tokenizer: Tokenizer

    @property
    def fingerprint(self) -> str:
        return self._index.fingerprint

    @property
    def chunk_ids(self) -> frozenset[str]:
        return frozenset(self._index.lengths)

    def __post_init__(self) -> None:
        self._check_tokenizer()

    def _check_tokenizer(self) -> None:
        if self._tokenizer.fingerprint != self.fingerprint:
            raise ValueError("BM25 tokenizer mismatch, rebuild sparse index")

    def retrieve(
        self, query: str, *, limit: int, domain: frozenset[str] | None = None
    ) -> tuple[Candidate, ...]:
        self._check_tokenizer()
        return self._index.rank(self._tokenizer.tokenize(query), limit, domain)


class SparseIndexes:
    def __init__(
        self, root: Path | None, writer: Writer, is_draft: Callable[[str, str], bool]
    ):
        self._is_draft = is_draft
        self._directory = root / "indexes" / "bm25" if root else None
        self._memory: dict[str, InvertedIndex] = {}
        self._writer = writer

    @staticmethod
    def _key(collection_id: str, generation: str) -> str:
        return sha256(json.dumps([collection_id, generation]).encode()).hexdigest()

    def build(
        self,
        collection_id: str,
        generation: str,
        chunks: Iterable[Chunk],
        tokenizer: Tokenizer,
    ) -> SparseIndex:
        key = self._key(collection_id, generation)
        with self._writer.access():
            if key in self._memory or (
                self._directory and (self._directory / key).exists()
            ):
                raise ValueError("Sparse index generation already exists")
            index = InvertedIndex.build(chunks, tokenizer)
            bound = SparseIndex(index, tokenizer)
            if self._directory is None:
                self._memory[key] = index
            else:
                self._directory.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(
                    dir=self._directory, delete_on_close=False
                ) as temp:
                    temp.write(index.model_dump_json().encode())
                    temp.close()
                    Path(temp.name).replace(self._directory / key)
            return bound

    def stage(
        self,
        collection_id: str,
        generation: str,
        chunks: Iterable[Chunk],
        tokenizer: Tokenizer,
        ids: Sequence[str],
    ) -> SparseIndex:
        self.build(collection_id, generation, chunks, tokenizer)
        index = self._read(collection_id, generation, tokenizer)
        if index.chunk_ids != set(ids):
            raise ValueError("Sparse chunk ID mismatch")
        return index

    def open(
        self, collection_id: str, generation: str, tokenizer: Tokenizer
    ) -> SparseIndex:
        with self._writer.access():
            if self._is_draft(collection_id, generation):
                raise KeyError("Unknown index generation")
        return self._read(collection_id, generation, tokenizer)

    def _read(
        self, collection_id: str, generation: str, tokenizer: Tokenizer
    ) -> SparseIndex:
        key = self._key(collection_id, generation)
        with self._writer.read():
            if self._directory is None:
                index = self._memory[key]
            else:
                index = InvertedIndex.model_validate_json(
                    (self._directory / key).read_bytes()
                )
            return SparseIndex(index, tokenizer)
