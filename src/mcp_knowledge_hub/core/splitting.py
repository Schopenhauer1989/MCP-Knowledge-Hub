import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol

from ..contracts import Chunk, ChunkSet, DocumentBlock, DocumentVersion, SourceRange


class TokenCounter(Protocol):
    @property
    def fingerprint(self) -> str: ...

    @property
    def max_input_tokens(self) -> int: ...

    def count(self, text: str, *, add_special_tokens: bool) -> int: ...


def _identity(*parts: str | int) -> str:
    return sha256(json.dumps(parts).encode()).hexdigest()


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

    def _overlap(self, text: str, start: int, end: int, prefix: str) -> int:
        return _fit_length(
            end - start,
            lambda n: (
                self.counter.count(text[end - n : end], add_special_tokens=False)
                <= self.overlap
                and self._fits(prefix + text[end - n : end + 1])
            ),
        )

    def _window_end(
        self, text: str, start: int, end: int, prefix: str, structured: bool
    ) -> int:
        width = _fit_length(
            len(text) - end, lambda n: self._fits(prefix + text[start : end + n])
        )
        if not width:
            raise ValueError("split: no room for body within token budget")
        limit = end + width
        if limit == len(text):
            return limit
        pattern = r"\n" if structured else r"[。？！.!?]"
        for match in re.finditer(pattern, text[end:limit]):
            candidate = end + match.end()
            if self._fits(prefix + text[start:candidate]):
                limit = candidate
        return limit

    def _oversized(
        self, block: DocumentBlock, text: str
    ) -> Iterator[tuple[tuple[SourceRange, ...], str, str | None]]:
        prefix = self._prefix(block)
        header = ""
        reason = None
        if self.provider == "structure_aware" and block.kind in {"table", "code"}:
            reason = f"{block.kind}_exceeds_token_budget"
            first, newline, _ = text.partition("\n")
            header = first + newline
            if block.kind == "code" and not re.search(r"`{3,}|~{3,}", first):
                header = "code\n"
        start = end = 0
        context = prefix
        while end < len(text):
            end = self._window_end(text, start, end, context, reason is not None)
            span = SourceRange(
                block_id=block.block_id,
                start=block.range.start + start,
                end=block.range.start + end,
            )
            yield (span,), context, reason
            if end == len(text):
                break
            context = prefix + header
            if header and text.startswith(header):
                start = max(start, min(len(header), end))
            start = end - self._overlap(text, start, end, context)

    def _pieces(
        self, version: DocumentVersion
    ) -> Iterator[tuple[tuple[SourceRange, ...], str, str | None]]:
        pending: list[SourceRange] = []
        path = ()
        retrieval = prefix = ""
        for block in version.blocks:
            text = block.range.read(version.normalized_text)
            if pending and (
                path != block.heading_path
                or block.kind == "heading"
                or not self._fits(retrieval + text)
            ):
                yield tuple(pending), prefix, None
                retained = ""
                keep = 0
                if (
                    path == block.heading_path
                    and block.kind != "heading"
                    and self.overlap
                ):
                    prefix = self._prefix(block)
                    for span in reversed(pending):
                        candidate = span.read(version.normalized_text) + retained
                        if (
                            self.counter.count(candidate, add_special_tokens=False)
                            > self.overlap
                        ):
                            break
                        if not self._fits(prefix + candidate + text):
                            break
                        retained = candidate
                        keep += 1
                if retained:
                    retrieval = prefix + retained
                    del pending[:-keep]
                else:
                    pending.clear()
            if not pending:
                path = block.heading_path
                retrieval = prefix = self._prefix(block)
                if not self._fits(prefix + text):
                    yield from self._oversized(block, text)
                    continue
            pending.append(
                SourceRange(
                    block_id=block.block_id,
                    start=block.range.start,
                    end=block.range.end,
                )
            )
            retrieval += text
        if pending:
            yield tuple(pending), prefix, None

    def split(self, version: DocumentVersion) -> ChunkSet:
        fingerprint = _identity(
            "split/1",
            self.provider,
            self.chunk_size,
            self.overlap,
            self.transform,
            self.counter.fingerprint,
            self.counter.max_input_tokens,
        )
        set_id = _identity(version.id, fingerprint)
        chunks = []
        paths = {b.block_id: b.heading_path for b in version.blocks}
        for spans, prefix, reason in self._pieces(version):
            text = "".join(span.read(version.normalized_text) for span in spans)
            chunks.append(
                Chunk(
                    id=_identity(set_id, len(chunks)),
                    chunk_set_id=set_id,
                    document_version_id=version.id,
                    source_ranges=spans,
                    original_text=text,
                    retrieval_text=prefix + text,
                    metadata={
                        "heading_path": paths[spans[0].block_id],
                        **({"split_reason": reason} if reason else {}),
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
