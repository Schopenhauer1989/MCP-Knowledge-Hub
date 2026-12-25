from bisect import bisect_left
from collections import Counter
from collections.abc import Collection
from math import log2
from statistics import fmean

from ..contracts.dataset import CandidateLabel, ChunkTarget, Evidence, issue_statuses
from ..contracts.documents import Excerpt, Read
from ..contracts.evaluation import (
    COMPLETED_STATUSES,
    EvaluationBatch,
    MetricResult,
    RankedHit,
)
from ..contracts.execution import EvidenceReference


def evidence_coverage(
    target: Evidence | Read, hits: Collection[Excerpt | EvidenceReference]
) -> float:
    intervals = sorted(
        (span.start, span.end)
        for hit in hits
        if hit.document_version_id == target.document_version_id
        for span in hit.source_ranges
    )
    total = 0
    cursor = target.start
    for start, end in intervals:
        total += max(0, min(end, target.end) - max(start, cursor))
        cursor = max(cursor, end)
    return total / (target.end - target.start)


type Target = Evidence | Read | ChunkTarget | str


def target_coverage(target: Target, hits: tuple[RankedHit, ...]) -> float:
    if isinstance(target, (Evidence, Read)):
        return evidence_coverage(target, hits)
    if isinstance(target, ChunkTarget):
        return any(target in hit.chunks for hit in hits)
    return any(target == hit.document_version_id for hit in hits)


def meets_threshold(value: float, threshold: float) -> bool:
    return value > 0 and value >= threshold


def scores(
    targets: tuple[Target, ...], hits: tuple[RankedHit, ...], threshold: float
) -> dict[str, float]:
    coverage = [target_coverage(target, hits) for target in targets]

    count = sum(meets_threshold(value, threshold) for value in coverage)
    reciprocal = 0.0
    if count:
        rank = bisect_left(
            range(len(hits) + 1),
            True,
            key=lambda end: any(
                meets_threshold(target_coverage(target, hits[:end]), threshold)
                for target in targets
            ),
        )
        reciprocal = 1 / rank
    scores: dict[str, float] = {
        "hit_rate": count > 0,
        "full_hit_rate": count == len(targets),
        "partial_hit_rate": 0 < count < len(targets),
        "miss_rate": count == 0,
        "recall": count / len(targets),
        "mrr": reciprocal,
    }
    if isinstance(targets[0], (Evidence, Read)):
        scores["evidence_coverage"] = fmean(coverage)
    return scores


def ranking(
    labels: tuple[CandidateLabel, ...], hits: tuple[RankedHit, ...]
) -> dict[str, float]:
    if not labels or not hits or any(len(hit.chunks) != 1 for hit in hits):
        return {}
    grades = {(label.chunk_set_id, label.chunk_id): label.relevance for label in labels}
    keys = [(hit.chunks[0].chunk_set_id, hit.chunks[0].chunk_id) for hit in hits]
    if len(set(keys)) != len(keys) or not set(keys) <= grades.keys():
        return {}
    ranked = [grades[key] for key in keys]
    result = {"precision": fmean(value > 0 for value in ranked)}
    if any(isinstance(grade, bool) for grade in grades.values()):
        return result
    ideal = sorted(grades.values(), reverse=True)[: len(ranked)]
    if ideal[0]:

        def dcg(values: list[int]) -> float:
            return sum(
                (2.0 ** (value - ideal[0]) - 2.0 ** (-ideal[0])) / log2(i + 2)
                for i, value in enumerate(values)
            )

        result["ndcg"] = dcg(ranked) / dcg(ideal)
    return result


def mean_metric(
    stage: str,
    values: dict[str, float],
    missing: str,
    *,
    higher: bool = True,
    threshold: float | None = None,
) -> MetricResult:
    return MetricResult(
        stage=stage,
        case_values=values,
        n_valid=len(values),
        value=fmean(values.values()) if values else None,
        higher_is_better=higher,
        status="success" if values else "skipped",
        reason=None if values else missing,
        evidence_threshold=threshold,
    )


def request_counts(batch: EvaluationBatch) -> dict[str, MetricResult]:
    counts = Counter(sample.status for sample in batch.samples)
    counts.update(issue_statuses(batch.issues).values())
    total = counts.total()
    counts["total"] = total
    return {
        f"custom.request.{status}": MetricResult(
            value=counts[status],
            unit="count",
            n_valid=total,
            stage="request",
            status="success",
            higher_is_better=status == "total",
            case_values={},
        )
        for status in (
            "total",
            "stale",
            "invalid",
            "pending",
            "degraded",
            "skipped",
            "error",
            "timeout",
        )
    }


def percentile_99(values: Collection[float]) -> float:
    return sorted(values)[(99 * len(values) - 1) // 100]


def latency(batch: EvaluationBatch) -> MetricResult:
    times = {
        sample.case_id: sample.latency_ms
        for sample in batch.samples
        if sample.status in COMPLETED_STATUSES and sample.latency_ms is not None
    }
    return MetricResult(
        stage="request",
        case_values=times,
        n_valid=len(times),
        conditions=batch.conditions,
        unit="ms",
        higher_is_better=False,
        status="success" if times else "skipped",
        reason=None if times else "no_latency_samples",
        value=percentile_99(times.values()) if times else None,
    )
