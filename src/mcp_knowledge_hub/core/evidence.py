from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from ..contracts import Candidate, Chunk, ContextItem, SourceRange
from ..contracts.documents import Excerpt
from ..contracts.execution import ContextHit, ContextProgress
from ..contracts.storage import SnapshotMember


def overlaps(left: Excerpt, right: Excerpt) -> bool:
    return left.document_version_id == right.document_version_id and any(
        a.start < b.end and b.start < a.end
        for a in left.source_ranges
        for b in right.source_ranges
    )


def group_overlapping_chunks(ranked: Iterable[Chunk]) -> list[tuple[Chunk, ...]]:
    groups: list[list[Chunk]] = []
    for chunk in reversed(tuple(ranked)):
        joined = [chunk]
        separate = []
        for group in groups:
            if any(overlaps(chunk, other) for other in group):
                joined.extend(group)
            else:
                separate.append(group)
        groups = [joined, *separate]
    return [tuple(group) for group in groups]


def union(chunks: tuple[Chunk, ...]) -> tuple[tuple[SourceRange, ...], str]:
    pieces = []
    for chunk in chunks:
        offset = 0
        for span in chunk.source_ranges:
            end = offset + span.end - span.start
            pieces.append((span, chunk.original_text[offset:end]))
            offset = end

    ranges: list[SourceRange] = []
    parts = []
    for span, text in sorted(pieces, key=lambda piece: piece[0].start):
        if ranges and ranges[-1].end > span.start:
            previous = ranges[-1]
            if previous.end >= span.end:
                continue
            text = text[previous.end - span.start :]
            if previous.block_id == span.block_id:
                span = SourceRange(
                    block_id=span.block_id, start=previous.start, end=span.end
                )
                ranges.pop()
            else:
                span = SourceRange(
                    block_id=span.block_id, start=previous.end, end=span.end
                )
        ranges.append(span)
        parts.append(text)
    return tuple(ranges), "".join(parts)


@dataclass(frozen=True)
class EvidenceId:
    set_id: str
    chunk_ids: tuple[str, ...]
    length: int | None = None

    def __str__(self) -> str:
        suffix = f":{self.length}" if self.length is not None else ""
        return f"{self.set_id}:{','.join(self.chunk_ids)}{suffix}"

    @classmethod
    def parse(cls, value: str) -> "EvidenceId":
        set_id, ids, *suffix = value.split(":", 2)
        return cls(set_id, tuple(ids.split(",")), int(suffix[0]) if suffix else None)


def excerpt(
    member: SnapshotMember, chunks: tuple[Chunk, ...], length: int | None = None
) -> ContextItem:
    chunk = chunks[0]
    path = chunk.metadata.get("heading_path")
    title = " / ".join(str(part) for part in path) if isinstance(path, tuple) else ""
    ref = EvidenceId(chunk.chunk_set_id, tuple(c.id for c in chunks))
    ranges, text = union(chunks)
    item = ContextItem(
        evidence_id=str(ref),
        collection_id=member.document.collection_id,
        title=title or member.document.source_key,
        document_version_id=chunk.document_version_id,
        source_ranges=ranges,
        chunk_ids=ref.chunk_ids,
        text=text,
        truncated=False,
    )
    return clip_item(item, length) if length is not None else item


def clip_item(item: ContextItem, length: int) -> ContextItem:
    if not 0 < length < len(item.text):
        raise ValueError("Invalid visible prefix")
    ref = EvidenceId.parse(item.evidence_id)
    clipped = EvidenceId(ref.set_id, ref.chunk_ids, length)
    ranges = []
    remaining = length
    for span in item.source_ranges:
        end = min(span.start + remaining, span.end)
        ranges.append(SourceRange(block_id=span.block_id, start=span.start, end=end))
        remaining -= end - span.start
        if not remaining:
            break
    return item.model_copy(
        update={
            "evidence_id": str(clipped),
            "text": item.text[:length],
            "source_ranges": tuple(ranges),
            "truncated": True,
        }
    )


@dataclass(frozen=True, kw_only=True)
class ContextBudget:
    top_k: int
    max_tokens: int

    def pack(
        self,
        candidates: tuple[Candidate, ...],
        chunks: Mapping[str, tuple[SnapshotMember, Chunk]],
        fit_prefix: Callable[[str, int], tuple[int, int]],
    ) -> tuple[tuple[ContextItem, ...], ContextProgress]:
        hits = []
        items = []
        remaining = self.max_tokens
        for group in group_overlapping_chunks(
            chunks[c.chunk_id][1] for c in candidates
        ):
            ids = tuple(chunk.id for chunk in group)
            if len(items) >= self.top_k:
                hits.append(ContextHit(chunk_ids=ids, reason="top_k"))
                continue
            if remaining == 0:
                hits.append(ContextHit(chunk_ids=ids, reason="max_tokens"))
                continue
            item = excerpt(chunks[group[0].id][0], group)
            length, cost = fit_prefix(item.text, remaining)
            if not length:
                hits.append(ContextHit(chunk_ids=ids, reason="max_tokens"))
                continue
            omitted = ()
            if length < len(item.text):
                item = clip_item(item, length)
                omitted = tuple(c.id for c in group if not overlaps(c, item))
            remaining -= cost
            items.append(item)
            hits.append(
                ContextHit(
                    chunk_ids=ids,
                    rank=len(items),
                    tokens_used=cost,
                    truncated=item.truncated,
                    reason="max_tokens" if item.truncated else None,
                    omitted_chunk_ids=omitted,
                )
            )
        return tuple(items), ContextProgress(
            top_k=self.top_k, max_tokens=self.max_tokens, hits=tuple(hits)
        )
