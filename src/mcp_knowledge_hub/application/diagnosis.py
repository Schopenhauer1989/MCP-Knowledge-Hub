from bisect import bisect_left
from collections.abc import Mapping
from typing import Literal

from ..contracts.base import Contract, FrozenMap
from ..contracts.documents import Read
from ..contracts.execution import (
    EvidenceReference,
    FusionHit,
    RerankHit,
    Trace,
    TraceEvent,
)
from ..core.evaluation import evidence_coverage


class CandidatePosition(Contract):
    chunk_ids: tuple[str, ...]
    rank: int | None
    retained: bool
    reference: EvidenceReference | None
    reason: str | None = None
    original_rank: int | None = None
    contributions: FrozenMap[float] | None = None
    truncated: bool = False
    omitted_chunk_ids: tuple[str, ...] = ()


class StageDiagnosis(Contract):
    status: str
    top_k: int | None = None
    max_tokens: int | None = None
    coverage: float | None = None
    first_rank: int | None = None
    candidates: tuple[CandidatePosition, ...] = ()
    checks: tuple[str, ...] = ()


class SegmentDiagnosis(Contract):
    target: Read
    stages: FrozenMap[StageDiagnosis]


class Diagnosis(Contract):
    trace_id: str
    threshold: float
    status: str
    source_readable: bool
    scope: Literal["server_retrieval_only"] = "server_retrieval_only"
    stages: FrozenMap[StageDiagnosis]
    segments: tuple[SegmentDiagnosis, ...]


def positions(event: TraceEvent, refs: Mapping[str, EvidenceReference]):
    if event.context:
        for group in event.context.hits:
            yield CandidatePosition(
                chunk_ids=group.chunk_ids,
                rank=group.rank,
                retained=group.rank is not None,
                reference=group.reference,
                reason=group.reason,
                truncated=group.truncated,
                omitted_chunk_ids=group.omitted_chunk_ids,
            )
    elif event.route:
        for candidate in event.route.hits:
            yield CandidatePosition(
                chunk_ids=(candidate.chunk_id,),
                rank=candidate.rank,
                retained=True,
                reference=(event.references or {}).get(candidate.chunk_id),
            )
    else:
        for hit in event.ranked_hits or ():
            yield CandidatePosition(
                chunk_ids=(hit.chunk_id,),
                rank=hit.rank,
                retained=hit.drop_reason is None,
                reference=refs.get(hit.chunk_id),
                reason=hit.drop_reason,
                original_rank=hit.original_rank if isinstance(hit, RerankHit) else None,
                contributions=hit.contributions if isinstance(hit, FusionHit) else None,
            )


def missing_record(event: TraceEvent, refs: Mapping[str, EvidenceReference]) -> bool:
    if event.kind == "start":
        return True
    if event.kind != "success":
        return False
    if event.route:
        return event.route.candidate_count != len(event.route.hits) or any(
            item.chunk_id not in (event.references or {}) for item in event.route.hits
        )
    if event.context:
        return any(item.rank and not item.reference for item in event.context.hits)
    ranked = event.ranked_hits
    return ranked is None or any(item.chunk_id not in refs for item in ranked)


def inspect_stage(
    event: TraceEvent,
    refs: Mapping[str, EvidenceReference],
    target: Read,
    threshold: float,
):
    candidates = []
    visible = []
    ranks = []
    checks = ()
    for hit in positions(event, refs):
        before = tuple(refs[c] for c in hit.chunk_ids if c in refs)
        after = (hit.reference,) if hit.reference and hit.retained else ()
        prior = evidence_coverage(target, before)
        kept = evidence_coverage(target, after)
        if not (prior or kept):
            continue
        candidates.append(hit)
        if hit.rank and kept:
            visible.extend(after)
            ranks.append(hit.rank)
        if event.fusion and not hit.retained:
            checks = ("route_contributions", "fusion_limit")
        if (
            hit.original_rank
            and hit.rank
            and (hit.original_rank < hit.rank or not hit.retained)
        ):
            checks = ("rerank_order",)
        if event.context and hit.reason and kept < prior:
            checks = ("context_budget", "merged_ranges")

    def reached(end: int):
        value = evidence_coverage(target, visible[:end])
        return value > 0 and value >= threshold

    coverage = evidence_coverage(target, visible)
    if event.route and not coverage:
        checks = ("filters", "recall_limit", "index")
    first = None
    if coverage > 0 and coverage >= threshold:
        index = bisect_left(range(len(visible) + 1), True, key=reached)
        first = ranks[index - 1]
    limits = event.context or event.rerank or event
    return StageDiagnosis(
        status=event.kind,
        top_k=limits.top_k,
        max_tokens=event.context.max_tokens if event.context else None,
        candidates=tuple(candidates),
        coverage=coverage,
        first_rank=first,
        checks=checks,
    )


def diagnose(
    trace: Trace, targets: tuple[Read, ...], threshold: float, readable: bool
) -> Diagnosis:
    events = {event.stage: event for event in trace.events}
    refs = {
        key: ref
        for event in trace.events
        for key, ref in (event.references or {}).items()
    }

    def observations(target: Read | None):
        stages = {}
        for name in ("dense", "bm25", "fusion", "rerank", "context"):
            event = events.get(name)
            if not event:
                stages[name] = StageDiagnosis(
                    status="not_executed"
                    if trace.status in ("success", "degraded")
                    else "missing_record"
                )
                continue
            if missing_record(event, refs):
                stages[name] = StageDiagnosis(status="missing_record")
            elif target is None or event.kind != "success":
                limits = event.context or event.rerank or event
                stages[name] = StageDiagnosis(
                    status=event.kind,
                    top_k=limits.top_k,
                    max_tokens=event.context.max_tokens if event.context else None,
                    candidates=tuple(positions(event, refs)),
                )
            else:
                stages[name] = inspect_stage(event, refs, target, threshold)
        return stages

    segments = tuple(
        SegmentDiagnosis(target=target, stages=observations(target))
        for target in targets
    )
    return Diagnosis(
        trace_id=trace.trace_id,
        source_readable=readable,
        status=trace.status,
        segments=segments,
        stages=observations(None) if not targets else {},
        threshold=threshold,
    )
