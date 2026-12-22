from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Collection
from math import log2
from statistics import fmean

from ..contracts.dataset import CandidateLabel, ChunkTarget, Evidence
from ..contracts.evaluation import (
    EvaluationBatch,
    EvaluationSample,
    MetricResult,
    RankedHit,
)


def _coverage(target: Evidence, hits: tuple[RankedHit, ...]) -> float:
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


type Target = Evidence | ChunkTarget | str


def _fraction(target: Target, hits: tuple[RankedHit, ...]) -> float:
    if isinstance(target, Evidence):
        return _coverage(target, hits)
    if isinstance(target, ChunkTarget):
        return any(target in hit.chunks for hit in hits)
    return any(target == hit.document_version_id for hit in hits)


def _scores(
    targets: tuple[Target, ...], hits: tuple[RankedHit, ...], threshold: float
) -> dict[str, float]:
    coverage = [_fraction(target, hits) for target in targets]

    def reached(value: float) -> bool:
        return value > 0 and value >= threshold

    count = sum(map(reached, coverage))
    reciprocal = 0.0
    if count:
        rank = bisect_left(
            range(len(hits) + 1),
            True,
            key=lambda end: any(
                reached(_fraction(target, hits[:end])) for target in targets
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
    if isinstance(targets[0], Evidence):
        scores["evidence_coverage"] = fmean(coverage)
    return scores


def _ranking(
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


def _mean(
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


def _counts(batch: EvaluationBatch) -> dict[str, MetricResult]:
    counts = Counter(sample.status for sample in batch.samples)
    counts.update({issue.line: issue.status for issue in batch.issues}.values())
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


def _latency(batch: EvaluationBatch) -> MetricResult:
    times = {
        sample.case_id: sample.latency_ms
        for sample in batch.samples
        if sample.status in ("success", "degraded") and sample.latency_ms is not None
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


class CustomEvaluator:
    def required_fields(self) -> set[str]:
        return {"case_id", "annotation", "stages"}

    def supported_stages(self) -> set[str]:
        return {"dense", "bm25", "fusion", "rerank", "context", "request", "answer"}

    def __init__(self, evidence_threshold: float = 1, strict_routes: bool = True):
        if not 0 <= evidence_threshold <= 1:
            raise ValueError("expected evidence_threshold in [0,1]")
        self.threshold = evidence_threshold
        self.strict_routes = strict_routes

    async def evaluate(self, batch: EvaluationBatch) -> dict[str, MetricResult]:
        metrics = _counts(batch)
        metrics["custom.request.latency_p99_ms"] = _latency(batch)
        eligible = [
            sample
            for sample in batch.samples
            if sample.status == "success"
            or (sample.status == "degraded" and not self.strict_routes)
        ]
        for stage in sorted(
            {name for sample in batch.samples for name in sample.stages}
        ):
            if stage in self.supported_stages():
                metrics.update(self._stage_metrics(stage, eligible))
        for decision, key in (
            ("abstain", "abstention_rate"),
            ("answered", "wrong_answer_rate"),
        ):
            decisions = {
                sample.case_id: float(sample.answer_decision == decision)
                for sample in eligible
                if not sample.annotation.answerable
                and sample.answer_decision is not None
            }
            metrics[f"custom.answer.{key}"] = _mean(
                "answer", decisions, "no_answer_decision", higher=decision == "abstain"
            )
        return metrics

    def _stage_metrics(
        self, stage: str, eligible: list[EvaluationSample]
    ) -> dict[str, MetricResult]:
        values: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
        metrics = {}
        has_samples = False
        for sample in eligible:
            labels = sample.annotation
            if not labels.answerable or stage not in sample.stages:
                continue
            has_samples = True
            hits = sample.stages[stage].hits
            for name, value in _ranking(labels.candidate_labels, hits).items():
                values["candidate", name][sample.case_id] = value
            for kind, targets in (
                ("evidence", labels.evidence),
                ("chunk", labels.relevant_chunks),
                ("document", labels.relevant_documents),
            ):
                if targets:
                    for name, value in _scores(targets, hits, self.threshold).items():
                        values[kind, name][sample.case_id] = value
        base = (
            "hit_rate",
            "full_hit_rate",
            "partial_hit_rate",
            "miss_rate",
            "recall",
            "mrr",
        )
        for kind, names in {
            "evidence": (*base, "evidence_coverage"),
            "document": base,
            "chunk": base,
            "candidate": ("precision", "ndcg"),
        }.items():
            for name in names:
                missing = {
                    "precision": "no_comparable_candidates",
                    "ndcg": "no_graded_candidates",
                }.get(name, f"no_{kind}_reference")
                metrics[f"custom.{stage}.{kind}.{name}"] = _mean(
                    stage,
                    values[kind, name],
                    missing if has_samples else "no_valid_samples",
                    higher=name != "miss_rate",
                    threshold=self.threshold if kind == "evidence" else None,
                )
        return metrics
