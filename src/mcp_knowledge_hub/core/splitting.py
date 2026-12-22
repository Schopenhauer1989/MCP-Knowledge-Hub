import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol, runtime_checkable

from ..contracts import Chunk, ChunkSet, DocumentBlock, DocumentVersion, SourceRange


class TokenCounter(Protocol):
    @property
    def fingerprint(self) -> str: ...

    @property
    def max_input_tokens(self) -> int: ...

    def count(self, text: str, *, add_special_tokens: bool) -> int: ...


@runtime_checkable
class BoundedTokenCounter(TokenCounter, Protocol):
    @property
    def max_chars_per_token(self) -> int: ...


def _identity(*parts: str | int) -> str:
    return sha256(json.dumps(parts).encode()).hexdigest()


@dataclass(frozen=True)
class _Piece:
    spans: tuple[SourceRange, ...]
    heading_path: tuple[str, ...]
    prefix: str
    reason: str | None = None


@dataclass(frozen=True)
class Splitter:
    provider: str
    chunk_size: int
    overlap: int
    transform: str
    counter: TokenCounter

    def _fits(self, text: str) -> bool:
        limit = min(self.chunk_size, self.counter.max_input_tokens)
        return self.counter.count(text, add_special_tokens=True) <= limit

    def _prefix(self, block: DocumentBlock) -> str:
        titles = block.heading_path
        if block.kind == "heading":
            titles = titles[:-1]
        if self.transform == "none" or not titles:
            return ""
        return " / ".join(titles) + "\n"

    def _next_start(
        self, text: str, start: int, end: int, prefix: str, boundary: re.Pattern[str]
    ) -> int:
        if not self.overlap:
            return end
        target = end + 1
        aligned = boundary.match(text, end - 1)
        if aligned:
            following = boundary.search(text, end)
            target = following.end() if following else len(text)
            if not self._fits(prefix + text[end:target]):
                return end

        def can_reuse(length: int) -> bool:
            suffix = text[end - length : end]
            return self.counter.count(
                suffix, add_special_tokens=False
            ) <= self.overlap and self._fits(prefix + suffix + text[end:target])

        candidate = end - _fit_length(end - start, can_reuse)
        if aligned and candidate and not boundary.match(text, candidate - 1):
            match = boundary.search(text, candidate, end)
            if not match or not can_reuse(end - match.end()):
                return end
            return match.end()
        return candidate

    def _window_end(
        self, text: str, start: int, end: int, prefix: str, boundary: re.Pattern[str]
    ) -> int:
        width = _fit_length(
            len(text) - end, lambda n: self._fits(prefix + text[start : end + n])
        )
        if not width:
            limit_tokens = min(self.chunk_size, self.counter.max_input_tokens)
            last = len(text)
            if isinstance(self.counter, BoundedTokenCounter):
                max_chars = limit_tokens * self.counter.max_chars_per_token
                last = min(last, start + max_chars - len(prefix))
            for candidate in range(end + 2, last + 1):
                if self._fits(prefix + text[start:candidate]):
                    return candidate
            raise ValueError(
                f"split: no room for body within token budget of {limit_tokens}"
            )
        limit = end + width
        if limit == len(text):
            return limit
        for match in reversed(list(boundary.finditer(text, end, limit))):
            if self._fits(prefix + text[start : match.end()]):
                return match.end()
        return limit

    def _oversized(self, block: DocumentBlock, text: str) -> Iterator[_Piece]:
        prefix = self._prefix(block)
        header = ""
        reason = None
        if self.provider == "structure_aware" and block.kind in {"table", "code"}:
            reason = f"{block.kind}_exceeds_token_budget"
            if block.kind == "table":
                header = text.partition("\n")[0] + "\n"
            else:
                header = (block.code_fence or "code") + "\n"
        boundary = re.compile(r"\n" if reason else r"[。？！.!?]")
        start = end = 0
        context = prefix
        while end < len(text):
            end = self._window_end(text, start, end, context, boundary)
            span = SourceRange(
                block_id=block.block_id,
                page=block.page,
                start=block.range.start + start,
                end=block.range.start + end,
            )
            yield _Piece((span,), block.heading_path, context, reason)
            if end == len(text):
                break
            context = prefix + header
            if header and text.startswith(header):
                start = max(start, min(len(header), end))
            start = self._next_start(text, start, end, context, boundary)

    def _retain_blocks(
        self, pending: list[SourceRange], source: str, prefix: str, text: str
    ) -> tuple[list[SourceRange], str]:
        retained = ""
        first = len(pending)
        for span in reversed(pending):
            candidate = span.read(source) + retained
            if self.counter.count(candidate, add_special_tokens=False) > self.overlap:
                break
            if not self._fits(prefix + candidate + text):
                break
            retained = candidate
            first -= 1
        return pending[first:], retained

    def _pieces(self, version: DocumentVersion) -> Iterator[_Piece]:
        pending: list[SourceRange] = []
        path = ()
        source = version.normalized_text
        body = prefix = ""
        for block in version.blocks:
            text = block.range.read(source)
            new_section = (
                path != block.heading_path
                or block.kind == "heading"
                or (bool(pending) and pending[-1].page != block.page)
            )
            if pending and (new_section or not self._fits(prefix + body + text)):
                yield _Piece(tuple(pending), path, prefix)
                prefix = self._prefix(block)
                if new_section or not self.overlap:
                    pending, body = [], ""
                else:
                    pending, body = self._retain_blocks(pending, source, prefix, text)
            if not pending:
                path = block.heading_path
                prefix = self._prefix(block)
                if not self._fits(prefix + text):
                    yield from self._oversized(block, text)
                    continue
            pending.append(
                SourceRange(
                    block_id=block.block_id,
                    page=block.page,
                    start=block.range.start,
                    end=block.range.end,
                )
            )
            body += text
        if pending:
            yield _Piece(tuple(pending), path, prefix)

    @property
    def fingerprint(self) -> str:
        return _identity(
            "split/2",
            self.provider,
            self.chunk_size,
            self.overlap,
            self.transform,
            self.counter.fingerprint,
            self.counter.max_input_tokens,
        )

    def split(self, version: DocumentVersion) -> ChunkSet:
        fingerprint = self.fingerprint
        set_id = _identity(version.id, fingerprint)
        chunks = []
        for piece in self._pieces(version):
            text = "".join(span.read(version.normalized_text) for span in piece.spans)
            chunks.append(
                Chunk(
                    id=_identity(set_id, len(chunks)),
                    chunk_set_id=set_id,
                    document_version_id=version.id,
                    source_ranges=piece.spans,
                    original_text=text,
                    retrieval_text=piece.prefix + text,
                    metadata={
                        "heading_path": piece.heading_path,
                        **({"split_reason": piece.reason} if piece.reason else {}),
                    },
                )
            )
        return ChunkSet(
            id=set_id,
            document_version_id=version.id,
            splitter_fingerprint=fingerprint,
            chunks=tuple(chunks),
        )


def _fit_length(size: int, fits: Callable[[int], bool]) -> int:
    low, high = 0, 1
    while high < size and fits(high):
        low, high = high, high * 2
    high = min(high, size)
    while low < high:
        mid = (low + high + 1) // 2
        if fits(mid):
            low = mid
        else:
            high = mid - 1
    return low
