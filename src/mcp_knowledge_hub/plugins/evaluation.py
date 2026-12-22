from collections import defaultdict

from ..contracts.evaluation import EvaluationBatch, EvaluationSample, MetricResult
from ..core.evaluation import latency, mean_metric, ranking, request_counts, scores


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
        metrics = request_counts(batch)
        metrics["custom.request.latency_p99_ms"] = latency(batch)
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
            metrics[f"custom.answer.{key}"] = mean_metric(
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
            for name, value in ranking(labels.candidate_labels, hits).items():
                values["candidate", name][sample.case_id] = value
            for kind, targets in (
                ("evidence", labels.evidence),
                ("chunk", labels.relevant_chunks),
                ("document", labels.relevant_documents),
            ):
                if targets:
                    for name, value in scores(targets, hits, self.threshold).items():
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
                metrics[f"custom.{stage}.{kind}.{name}"] = mean_metric(
                    stage,
                    values[kind, name],
                    missing if has_samples else "no_valid_samples",
                    higher=name != "miss_rate",
                    threshold=self.threshold if kind == "evidence" else None,
                )
        return metrics
