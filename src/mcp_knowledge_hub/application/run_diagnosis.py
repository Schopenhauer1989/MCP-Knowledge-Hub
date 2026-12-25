from collections import Counter
from typing import Literal

from ..contracts.base import Contract
from ..contracts.dataset import ChunkTarget, DatasetIssue, issue_statuses
from ..contracts.evaluation import EvaluationStatus, StageResult
from ..contracts.execution import Trace
from ..contracts.storage import SnapshotMember
from ..core.evaluation import meets_threshold, target_coverage
from ..observability.events import read_trace
from ..observability.redaction import identifier
from .comparison import (
    Attempt,
    CaseResult,
    Exclusion,
    Report,
    Targets,
    fingerprint,
    request_fingerprint,
)
from .dataset import Case, Dataset
from .diagnosis import CHECKS, Diagnosis, diagnose
from .stage_results import retained_stages

Failure = Literal["recall", "fusion", "rerank", "context", "insufficient"]


class CaseDiagnosis(Contract):
    trace_id: str
    attempts: tuple[Attempt, ...]
    status: EvaluationStatus
    exclusion: Exclusion | Literal["unscored"] | None
    full_hit: bool | None
    failure: Failure | None
    checks: tuple[str, ...]
    target_status: Literal["recorded", "matched", "missing", "mismatch"]
    documents: tuple[str, ...]
    chunks: tuple[ChunkTarget, ...]
    diagnosis: Diagnosis | None


class RunDiagnosis(Contract):
    run_id: str
    dataset_hash: str
    snapshot_id: str
    threshold: float
    total: int
    n_valid: int
    incomplete: int
    counts: dict[str, int]
    exclusions: dict[str, int]
    issues: tuple[DatasetIssue, ...]
    cases: dict[str, CaseDiagnosis]


def _targets(
    report: Report,
    key: str,
    row: CaseResult,
    labels: dict[str, Case] | None,
    versions: dict[str, str],
):
    if row.targets:
        if row.target_fingerprint == row.target_identity(
            report.run_id, report.snapshot_id, report.dataset_hash, key
        ):
            return row.targets, "recorded"
        return None, "mismatch"
    if labels is None:
        return None, "missing"
    case = labels.get(key)
    if case and (
        request_fingerprint(case) == row.request
        and fingerprint(case.annotation.model_dump(mode="json")) == row.annotation
    ):
        return Targets.resolve(case.annotation, versions), "matched"
    return None, "mismatch"


def _full_hit(report: Report, key: str) -> bool | None:
    scores = [
        metric.case_values[key]
        for kind in ("evidence", "document", "chunk")
        if (metric := report.metrics.get(f"custom.context.{kind}.full_hit_rate"))
        and key in metric.case_values
    ]
    return all(scores) if scores else None


def _failure(
    report: Report, stages: dict[str, StageResult], targets: Targets
) -> Failure:
    if "context" not in stages:
        return "insufficient"
    routes = report.cutoffs.keys() & {"bm25", "dense"}
    recalled = tuple(
        hit for name in routes if name in stages for hit in stages[name].hits
    )

    def covered(target, hits):
        return meets_threshold(target_coverage(target, hits), report.evidence_threshold)

    missing = [
        target
        for target in (*targets.ranges, *targets.documents, *targets.chunks)
        if not covered(target, stages["context"].hits)
    ]
    if routes <= stages.keys() and any(
        not covered(target, recalled) for target in missing
    ):
        return "recall"
    prior = recalled
    for name in ("fusion", "rerank", "context"):
        if name not in report.cutoffs:
            continue
        current = stages[name].hits if name in stages else None
        if (
            prior is not None
            and current is not None
            and any(
                covered(target, prior) and not covered(target, current)
                for target in missing
            )
        ):
            return name
        prior = current
    return "insufficient"


def _execution(root: str, report: Report, row: CaseResult):
    try:
        trace = read_trace(root, row.trace_id)
    except ValueError:
        return Trace(trace_id=row.trace_id, status="unreadable"), row.stages
    if not trace.events:
        return trace, row.stages
    if trace.events[0].stage == "agent" or row.agent_coverage:
        return Trace(trace_id=row.trace_id, status="agent"), row.stages
    mismatch = Trace(trace_id=row.trace_id, status="mismatch")
    if trace.run_id != report.run_id or any(
        event.trace_id != row.trace_id
        or event.run_id != report.run_id
        or event.parent_run_id != report.run_id
        or event.variant_id != report.variant_id
        or event.attempt != row.attempts[-1].attempt
        or event.snapshot_id != report.snapshot_id
        or event.config_fingerprint != report.config_fingerprint
        for event in trace.events
    ):
        return mismatch, row.stages
    try:
        observed = retained_stages(trace)
    except ValueError:
        return trace, row.stages
    if any(
        observed[name] != row.stages[name]
        for name in observed.keys() & row.stages.keys()
    ):
        return mismatch, {}
    return trace, row.stages | observed


def diagnose_run(
    report: Report,
    root: str,
    members: tuple[SnapshotMember, ...],
    stage: Failure | None = None,
    case_id: str | None = None,
    dataset: Dataset | None = None,
):
    versions = {m.chunk_set.document_version_id: m.document.id for m in members}
    labels = None
    if dataset:
        labels = (
            {identifier(c.id): c for c in dataset.cases}
            if dataset.dataset_hash == report.dataset_hash
            else {}
        )
    counts = Counter()
    exclusions = Counter(issue_statuses(report.issues).values())
    cases = {}
    n_valid = 0
    for key, row in report.cases.items():
        targets, status = _targets(report, key, row, labels, versions)
        exclusion = report.quality_exclusions.get(key)
        full_hit = None if exclusion else _full_hit(report, key)
        failure = None
        trace, stages = _execution(root, report, row) if targets else (None, {})
        if full_hit is None:
            exclusion = exclusion or "unscored"
            exclusions[exclusion] += 1
        else:
            n_valid += 1
            if not full_hit:
                failure = (
                    _failure(report, stages, targets)
                    if targets
                    and trace
                    and trace.status not in ("mismatch", "agent")
                    and row.agent_coverage is None
                    else "insufficient"
                )
                counts[failure] += 1
        if (stage and failure != stage) or (case_id and key != case_id):
            continue
        detail = None
        if targets and targets.ranges and trace:
            detail = diagnose(
                trace,
                targets.ranges,
                report.evidence_threshold,
                all(t.document_version_id in versions for t in targets.ranges),
                retained=stages,
            )
        cases[key] = CaseDiagnosis(
            trace_id=row.trace_id,
            attempts=row.attempts,
            status=row.status,
            exclusion=exclusion,
            full_hit=full_hit,
            failure=failure,
            checks=CHECKS.get(failure, ()) if failure else (),
            documents=targets.documents if targets else (),
            chunks=targets.chunks if targets else (),
            target_status=status,
            diagnosis=detail,
        )
    return RunDiagnosis(
        run_id=report.run_id,
        dataset_hash=report.dataset_hash,
        snapshot_id=report.snapshot_id,
        threshold=report.evidence_threshold,
        total=report.total,
        n_valid=n_valid,
        incomplete=counts.total(),
        counts=dict(counts),
        exclusions=dict(exclusions),
        issues=report.issues,
        cases=cases,
    )
