from hashlib import sha256
from typing import Self
from unicodedata import is_normalized

from pydantic import Field, PositiveInt, StrictInt, model_validator

from .base import Contract, FrozenJson, FrozenMap


class NoTextLayer(ValueError):
    pass


class Document(Contract):
    id: str
    collection_id: str
    source_id: str
    source_key: str


class TextRange(Contract):
    start: StrictInt
    end: StrictInt

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if not 0 <= self.start < self.end:
            raise ValueError("expected 0 <= start < end")
        return self

    def check_bounds(self, text: str) -> None:
        if self.end > len(text):
            raise ValueError("range exceeds text")

    def read(self, text: str) -> str:
        self.check_bounds(text)
        return text[self.start : self.end]


class Read(TextRange):
    document_id: str
    document_version_id: str


class SourceRange(TextRange):
    block_id: str
    page: PositiveInt | None = None


class DocumentBlock(Contract):
    block_id: str
    kind: str
    range: TextRange
    page: PositiveInt | None = None
    heading_path: tuple[str, ...] = ()
    code_fence: str | None = None


class DocumentVersion(Contract):
    id: str
    document_id: str
    file_hash: str
    parser_fingerprint: str
    normalized_text: str
    normalized_text_hash: str
    blocks: tuple[DocumentBlock, ...]

    @model_validator(mode="after")
    def check_source(self) -> Self:
        text = self.normalized_text
        if "\r" in text or not is_normalized("NFC", text):
            raise ValueError("expected LF line endings and NFC text")
        if sha256(text.encode()).hexdigest() != self.normalized_text_hash:
            raise ValueError("normalized text hash mismatch")
        if len({block.block_id for block in self.blocks}) != len(self.blocks):
            raise ValueError("duplicate block ID")
        for block in self.blocks:
            block.range.check_bounds(text)
        return self

    def read_ranges(self, ranges: tuple[SourceRange, ...]) -> tuple[str, ...]:
        blocks = {block.block_id: block for block in self.blocks}
        parts = []
        for span in ranges:
            block = blocks.get(span.block_id)
            if (
                block is None
                or span.page != block.page
                or span.start < block.range.start
                or span.end > block.range.end
            ):
                raise ValueError("range outside referenced block")
            parts.append(span.read(self.normalized_text))
        return tuple(parts)


class Excerpt(Contract):
    document_version_id: str
    source_ranges: tuple[SourceRange, ...] = Field(min_length=1)

    def _verify(self, version: DocumentVersion, visible: str) -> tuple[str, ...]:
        if version.id != self.document_version_id:
            raise ValueError("document version mismatch")
        parts = version.read_ranges(self.source_ranges)
        if "".join(parts) != visible:
            raise ValueError("visible text differs from source ranges")
        return parts


class Chunk(Excerpt):
    id: str
    chunk_set_id: str
    original_text: str
    retrieval_text: str
    metadata: FrozenMap[FrozenJson] = Field(default_factory=dict, validate_default=True)

    def verify_source(self, version: DocumentVersion) -> tuple[str, ...]:
        return self._verify(version, self.original_text)


class ChunkSet(Contract):
    id: str
    document_version_id: str
    splitter_fingerprint: str
    chunks: tuple[Chunk, ...]

    @model_validator(mode="after")
    def check_membership(self) -> Self:
        if any(
            chunk.chunk_set_id != self.id
            or chunk.document_version_id != self.document_version_id
            for chunk in self.chunks
        ):
            raise ValueError("chunk belongs to another set or version")
        if len({chunk.id for chunk in self.chunks}) != len(self.chunks):
            raise ValueError("duplicate chunk ID")
        return self
