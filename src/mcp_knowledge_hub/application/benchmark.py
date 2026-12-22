from collections.abc import Callable
from dataclasses import dataclass, replace

from ..contracts.dataset import issue_statuses
from ..contracts.evaluation import (
    EvaluationBatch,
    EvaluationSample,
    LatencyConditions,
    MetricResult,
)
from ..contracts.execution import ContractError, PipelineLink, Trace
from ..contracts.query import QueryResult
from ..contracts.storage import Snapshot
from ..observability.redaction import identifier
from .comparison import Attempt, CaseResult, Exclusion, Experiment, Report, fingerprint
from .dataset import Case, Dataset, Retriever
from .stage_results import retained_stages

type Retrieval = Callable[[PipelineLink], Retriever[QueryResult | ContractError]]


def _retrieve(
    case: Case,
    retriever: Retrieval,
    collection: str,
    run: str,
    variant_id: str,
    retry: bool,
):
    attempts = []
    while True:
        attempt = len(attempts) + 1
        pipeline = PipelineLink(
            run_id=run,
            parent_run_id=run,
            variant_id=variant_id,
            attempt=attempt,
        )
        result = case.retrieve(retriever(pipeline), collection)
        reason = result.code if isinstance(result, ContractError) else None
        attempts.append(
            Attempt(attempt=attempt, trace_id=result.trace_id, reason=reason)
        )
        if (
            not retry
            or attempt == 2
            or not isinstance(result, ContractError)
            or not result.retryable
        ):
            return result, tuple(attempts)


@dataclass(frozen=True)
class Run:
    id: str
    variant_id: str
    snapshot: Snapshot
    batch: EvaluationBatch
    cases: dict[str, CaseResult]
    exclusions: dict[str, Exclusion]

    def report(
        self,
        experiment: Experiment,
        metrics: dict[str, MetricResult],
        revision: str | None,
    ) -> Report:
        return Report(
            **experiment.model_dump(),
            run_id=self.id,
            variant_id=self.variant_id,
            total=len(self.cases) + len(issue_statuses(self.batch.issues)),
            issues=tuple(
                replace(i, case_id=identifier(i.case_id) if i.case_id else None)
                for i in self.batch.issues
            ),
            metric_version="custom-1",
            dataset_hash=self.batch.dataset_hash,
            snapshot_id=self.batch.snapshot_id,
            build_fingerprint=self.snapshot.build.build_fingerprint,
            space_id=self.snapshot.build.space.id,
            sparse_fingerprint=self.snapshot.sparse_fingerprint,
            git_revision=revision,
            cases=self.cases,
            quality_exclusions=self.exclusions,
            metrics=metrics,
        )


def run_cases(
    dataset: Dataset,
    snapshot: Snapshot,
    run: str,
    variant_id: str,
    retry: bool,
    retriever: Retrieval,
    trace_for: Callable[[str], Trace],
) -> Run:
    cases = {}
    exclusions = {}
    samples = []
    for case in dataset.cases:
        key = identifier(case.id)
        result, attempts = _retrieve(
            case, retriever, snapshot.build.collection_id, run, variant_id, retry
        )
        reason = attempts[-1].reason
        trace = trace_for(result.trace_id)
        if (
            not trace.events
            or trace.events[-1].stage != "root"
            or trace.events[-1].duration_ms is None
        ):
            raise ValueError("trace unavailable")
        if not reason:
            reason = next((e.error.code for e in trace.events if e.error), None)
        stages = retained_stages(trace)
        if isinstance(result, ContractError):
            status = "timeout" if reason == "TIMEOUT" else "error"
        else:
            status = "degraded" if result.status == "degraded" else "success"
        sample = EvaluationSample(
            case_id=key,
            query=case.query,
            annotation=case.annotation,
            stages=stages,
            status=status,
            latency_ms=trace.events[-1].duration_ms,
        )
        if isinstance(result, ContractError):
            exclusions[key] = sample.status
        elif not result.evaluation_eligible:
            exclusions[key] = "strict_routes"
        elif not case.annotation.answerable:
            exclusions[key] = "unanswerable"
        samples.append(sample)
        cases[key] = CaseResult(
            request=fingerprint(
                [case.query, case.user_filters.model_dump(mode="json")]
            ),
            annotation=fingerprint(case.annotation.model_dump(mode="json")),
            status=sample.status,
            reason=reason,
            attempts=attempts,
            trace_id=result.trace_id,
            stages=stages,
            tokens_used=0 if isinstance(result, ContractError) else result.tokens_used,
            truncated=any(
                h.truncated for e in trace.events if e.context for h in e.context.hits
            ),
        )
    batch = EvaluationBatch(
        dataset_hash=dataset.dataset_hash,
        snapshot_id=snapshot.build.generation,
        issues=dataset.issues,
        samples=tuple(samples),
        conditions=LatencyConditions(cache="no_query_cache", warmup=0, concurrency=1),
    )
    return Run(run, variant_id, snapshot, batch, cases, exclusions)
