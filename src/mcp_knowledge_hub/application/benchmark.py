from collections.abc import Callable
from dataclasses import dataclass, replace

from ..contracts.dataset import issue_statuses
from ..contracts.evaluation import (
    EvaluationBatch,
    EvaluationSample,
    LatencyConditions,
    MetricResult,
    StageResult,
)
from ..contracts.execution import ContractError, PipelineLink, Trace
from ..contracts.query import QueryResult
from ..contracts.storage import Snapshot
from ..core.evaluation import scores
from ..observability.redaction import identifier
from .comparison import (
    AgentCoverage,
    Attempt,
    CaseResult,
    Exclusion,
    Experiment,
    Report,
    Targets,
    fingerprint,
    request_fingerprint,
)
from .dataset import Case, Dataset, Retriever
from .stage_results import retained_stages


@dataclass(frozen=True)
class AgentRetrieval:
    trace_id: str
    retrievals: tuple[QueryResult, ...]
    answer: str | None
    degraded: bool
    strict_routes: bool

    @property
    def status(self):
        return "degraded" if self.degraded else "success"

    @property
    def evaluation_eligible(self):
        return not (self.strict_routes and self.degraded)

    @property
    def tokens_used(self):
        return sum(r.tokens_used for r in self.retrievals)


type Retrieval = Callable[
    [PipelineLink, Callable[[], None] | None],
    Retriever[QueryResult | AgentRetrieval | ContractError],
]


def _agent_stages(trace: Trace, case: Case, result: AgentRetrieval):
    stages = retained_stages(trace, attempt=1)
    if "context" not in stages:
        raise ValueError("trace unavailable")
    initial = stages["context"].hits
    final = initial
    if len(result.retrievals) > 1:
        supplement = retained_stages(trace, attempt=2)
        if "context" not in supplement:
            raise ValueError("trace unavailable")
        additional = supplement["context"].hits
        final += tuple(hit for hit in additional if hit not in initial)
        stages["context"] = StageResult(hits=final)
    coverage = None
    if (
        result.evaluation_eligible
        and case.annotation.answerable
        and (targets := case.annotation.evidence)
    ):
        before = scores(targets, initial, 1)["evidence_coverage"]
        after = scores(targets, final, 1)["evidence_coverage"]
        coverage = AgentCoverage(initial=before, final=after, delta=after - before)
    return stages, coverage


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
        result = case.retrieve(retriever(pipeline, case.authorize), collection)
        if case.authorize:
            case.authorize()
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
    progress: Callable[[int], None] | None = None,
) -> Run:
    cases = {}
    exclusions = {}
    samples = []
    documents = {
        m.chunk_set.document_version_id: m.document.id for m in snapshot.members
    }
    for case in dataset.cases:
        if progress:
            progress(len(samples))
        key = identifier(case.id)
        result, attempts = _retrieve(
            case, retriever, snapshot.build.collection_id, run, variant_id, retry
        )
        reason = attempts[-1].reason
        trace = trace_for(result.trace_id)
        if (
            not trace.events
            or trace.events[-1].stage not in {"root", "agent"}
            or trace.events[-1].duration_ms is None
        ):
            raise ValueError("trace unavailable")
        if not reason:
            reason = next((e.error.code for e in trace.events if e.error), None)
        coverage = None
        decision = None
        if isinstance(result, AgentRetrieval):
            decision = "answered" if result.answer else "abstain"
            stages, coverage = _agent_stages(trace, case, result)
        else:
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
            answer_decision=decision,
            answer=result.answer if isinstance(result, AgentRetrieval) else None,
        )
        if isinstance(result, ContractError):
            exclusions[key] = sample.status
        elif not result.evaluation_eligible:
            exclusions[key] = "strict_routes"
        elif not case.annotation.answerable:
            exclusions[key] = "unanswerable"
        samples.append(sample)
        row = CaseResult(
            targets=Targets.resolve(case.annotation, documents),
            request=request_fingerprint(case),
            annotation=fingerprint(case.annotation.model_dump(mode="json")),
            status=sample.status,
            reason=reason,
            attempts=attempts,
            agent_coverage=coverage,
            trace_id=result.trace_id,
            stages=stages,
            tokens_used=0 if isinstance(result, ContractError) else result.tokens_used,
            truncated=any(
                h.truncated for e in trace.events if e.context for h in e.context.hits
            ),
        )
        cases[key] = row.model_copy(
            update={
                "target_fingerprint": row.target_identity(
                    run, snapshot.build.generation, dataset.dataset_hash, key
                )
            }
        )
        if progress:
            progress(len(samples))
    batch = EvaluationBatch(
        dataset_hash=dataset.dataset_hash,
        snapshot_id=snapshot.build.generation,
        issues=dataset.issues,
        samples=tuple(samples),
        conditions=LatencyConditions(cache="no_query_cache", warmup=0, concurrency=1),
    )
    return Run(run, variant_id, snapshot, batch, cases, exclusions)
