from bisect import bisect_left
from collections.abc import Mapping
from typing import Literal

from ..contracts.base import Contract, FrozenMap
from ..contracts.documents import Read
from ..contracts.evaluation import StageResult
from ..contracts.execution import (
    EvidenceReference,
    FusionHit,
    RerankHit,
    Trace,
    TraceEvent,
)
from ..core.evaluation import evidence_coverage, meets_threshold

CHECKS = {
    "recall": ("filters", "recall_limit", "index"),
    "fusion": ("route_contributions", "fusion_limit"),
    "rerank": ("rerank_order",),
    "context": ("context_budget", "merged_ranges"),
}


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


def observe_stage(
    event: TraceEvent | None, refs: Mapping[str, EvidenceReference], complete: bool
) -> StageDiagnosis:
    if event is None:
        return StageDiagnosis(status="not_executed" if complete else "missing_record")
    limits = event.context or event.rerank or event
    return StageDiagnosis(
        status="missing_record" if missing_record(event, refs) else event.kind,
        top_k=limits.top_k,
        max_tokens=event.context.max_tokens if event.context else None,
        candidates=tuple(positions(event, refs)),
    )


def inspect_stage(
    name: str,
    stage: StageDiagnosis,
    refs: Mapping[str, EvidenceReference],
    target: Read,
    threshold: float,
    retained: StageResult | None = None,
):
    if retained is not None and stage.status in ("missing_record", "not_executed"):
        coverage, first = _coverage(
            target, retained.hits, range(1, len(retained.hits) + 1), threshold
        )
        return StageDiagnosis(status="report_only", coverage=coverage, first_rank=first)
    if stage.status != "success":
        return stage.model_copy(update={"candidates": ()})
    candidates = []
    visible = []
    ranks = []
    checks = ()
    for hit in stage.candidates:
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
        if name == "fusion" and not hit.retained:
            checks = CHECKS["fusion"]
        if (
            hit.original_rank
            and hit.rank
            and (hit.original_rank < hit.rank or not hit.retained)
        ):
            checks = CHECKS["rerank"]
        if name == "context" and hit.reason and kept < prior:
            checks = CHECKS["context"]

    coverage, first = _coverage(target, visible, ranks, threshold)
    if name in ("dense", "bm25") and not coverage:
        checks = CHECKS["recall"]
    return StageDiagnosis(
        status=stage.status,
        top_k=stage.top_k,
        max_tokens=stage.max_tokens,
        candidates=tuple(candidates),
        coverage=coverage,
        first_rank=first,
        checks=checks,
    )


def _coverage(target, visible, ranks, threshold):
    def reached(end: int):
        value = evidence_coverage(target, visible[:end])
        return meets_threshold(value, threshold)

    coverage = evidence_coverage(target, visible)
    first = None
    if meets_threshold(coverage, threshold):
        index = bisect_left(range(len(visible) + 1), True, key=reached)
        first = ranks[index - 1]
    return coverage, first


def diagnose(
    trace: Trace,
    targets: tuple[Read, ...],
    threshold: float,
    readable: bool,
    *,
    retained: Mapping[str, StageResult] | None = None,
) -> Diagnosis:
    events = {event.stage: event for event in trace.events}
    refs = {
        key: ref
        for event in trace.events
        for key, ref in (event.references or {}).items()
    }

    complete = trace.status in ("success", "degraded")
    stages = {
        name: observe_stage(events.get(name), refs, complete)
        for name in ("dense", "bm25", "fusion", "rerank", "context")
    }
    segments = tuple(
        SegmentDiagnosis(
            target=target,
            stages={
                name: inspect_stage(
                    name, stage, refs, target, threshold, (retained or {}).get(name)
                )
                for name, stage in stages.items()
            },
        )
        for target in targets
    )
    return Diagnosis(
        trace_id=trace.trace_id,
        source_readable=readable,
        status=trace.status,
        segments=segments,
        stages=stages if not targets else {},
        threshold=threshold,
    )
