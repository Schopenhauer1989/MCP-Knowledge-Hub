import json
from hashlib import sha256
from statistics import fmean
from typing import Annotated, Any, Literal, Self

from pydantic import Field, model_validator

from ..contracts.base import Contract, decode_json
from ..contracts.dataset import Annotation, ChunkTarget, DatasetIssue, issue_statuses
from ..contracts.documents import Read
from ..contracts.evaluation import (
    COMPLETED_STATUSES,
    EvaluationStatus,
    MetricResult,
    StageResult,
)
from ..core.evaluation import percentile_99
from ..observability.redaction import identifier
from .dataset import Case, safe_issue_reason

TraceId = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
Fingerprint = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


def fingerprint(value: object) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _stage_limits(settings: dict[str, str]) -> dict[str, str]:
    routes = {fingerprint(provider): provider for provider in ("dense", "bm25")}
    limits = {}
    for key, value in settings.items():
        if key.startswith("retrieval.routes.") and key.endswith(".provider"):
            route = routes.get(value)
            if not route or route in limits:
                raise ValueError("invalid routes")
            limits[route] = key.removesuffix("provider") + "top_k"
    if not limits:
        raise ValueError("missing routes")
    if len(limits) > 1:
        limits["fusion"] = "retrieval.fusion.top_k"
    if settings.get("retrieval.reranker.enabled") == fingerprint(True):
        limits["rerank"] = "retrieval.reranker.top_k"
    limits["context"] = "retrieval.context.top_k"
    return limits


def _settings(value: object, path: str = "") -> dict[str, Any]:
    if isinstance(value, dict) and value:
        items = value.items()
    elif isinstance(value, list) and value:
        items = enumerate(value)
    else:
        return {path: value}
    leaves = {}
    for name, item in items:
        if not path and name not in ("retrieval", "evaluation", "active"):
            leaves[name] = item
        else:
            leaves.update(_settings(item, f"{path}.{name}" if path else str(name)))
    return leaves


class Experiment(Contract):
    settings: dict[str, Fingerprint]
    components: dict[str, Fingerprint]
    config_fingerprint: str
    evidence_threshold: float
    cutoffs: dict[str, int]
    max_tokens: int

    @classmethod
    def from_config(
        cls,
        config: dict[str, Any],
        components: dict[str, object],
        config_fingerprint: str,
        retry: bool,
    ) -> Self:
        raw = _settings(config)
        settings = {key: fingerprint(value) for key, value in raw.items()}
        return cls(
            settings=settings | {"retry": fingerprint(retry)},
            components={
                key: fingerprint(component) for key, component in components.items()
            },
            config_fingerprint=config_fingerprint,
            evidence_threshold=config["evaluation"]["evidence_threshold"],
            cutoffs={
                stage: raw[path] for stage, path in _stage_limits(settings).items()
            },
            max_tokens=config["retrieval"]["context"]["max_tokens"],
        )

    def allows(self, variable: str) -> bool:
        return variable in self.settings and variable.startswith(
            ("retrieval.", "active.", "evaluation.")
        )


class Attempt(Contract):
    attempt: int
    trace_id: TraceId
    reason: str | None


class AgentCoverage(Contract):
    initial: float = Field(ge=0, le=1)
    final: float = Field(ge=0, le=1)
    delta: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def check_delta(self) -> Self:
        if self.final - self.initial != self.delta:
            raise ValueError("inconsistent coverage")
        return self


def request_fingerprint(case: Case):
    return fingerprint([case.query, case.user_filters.model_dump(mode="json")])


class Targets(Contract):
    ranges: tuple[Read, ...]
    documents: tuple[str, ...]
    chunks: tuple[ChunkTarget, ...]

    @classmethod
    def resolve(cls, annotation: Annotation, documents: dict[str, str]):
        return cls(
            ranges=tuple(
                Read(
                    document_id=documents[e.document_version_id],
                    document_version_id=e.document_version_id,
                    start=e.start,
                    end=e.end,
                )
                for e in annotation.evidence
            ),
            documents=annotation.relevant_documents,
            chunks=annotation.relevant_chunks,
        )


class CaseResult(Contract):
    targets: Targets | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    target_fingerprint: Fingerprint | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    agent_coverage: AgentCoverage | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    attempts: tuple[Attempt, ...]
    request: Fingerprint
    annotation: Fingerprint
    status: EvaluationStatus
    trace_id: TraceId
    reason: str | None
    stages: dict[str, StageResult]
    tokens_used: int
    truncated: bool

    def target_identity(
        self, run_id: str, snapshot_id: str, dataset_hash: str, case_id: str
    ):
        return fingerprint(
            [
                run_id,
                snapshot_id,
                dataset_hash,
                case_id,
                self.request,
                self.annotation,
                [attempt.model_dump() for attempt in self.attempts],
                self.targets.model_dump() if self.targets else None,
            ]
        )


type Exclusion = Literal["strict_routes", "error", "timeout", "unanswerable", "skipped"]


class Report(Experiment):
    run_id: TraceId
    variant_id: str
    total: int
    issues: tuple[DatasetIssue, ...]
    dataset_hash: str
    snapshot_id: str
    build_fingerprint: str
    space_id: str
    sparse_fingerprint: str | None
    git_revision: str | None
    metric_version: str
    cases: dict[str, CaseResult]
    quality_exclusions: dict[str, Exclusion]
    metrics: dict[Annotated[str, Field(pattern=r"^custom\.[a-z0-9_.]+$")], MetricResult]

    @model_validator(mode="after")
    def check_cases(self) -> Self:
        if (
            self.total != len(self.cases) + len(issue_statuses(self.issues))
            or identifier(self.variant_id) != self.variant_id
        ):
            raise ValueError("inconsistent batch")
        if not self.components.keys() <= {
            "embedding",
            "vector_store",
            "llm",
            "reranker",
        }:
            raise ValueError("invalid components")
        for issue in self.issues:
            if issue.reason != safe_issue_reason(issue.reason) or (
                issue.case_id is not None and identifier(issue.case_id) != issue.case_id
            ):
                raise ValueError("invalid issue")
        if self.settings.get("retrieval.context.max_tokens") != fingerprint(
            self.max_tokens
        ) or self.settings.get("evaluation.evidence_threshold") != fingerprint(
            self.evidence_threshold
        ):
            raise ValueError("inconsistent settings")
        limits = _stage_limits(self.settings)
        if limits.keys() != self.cutoffs.keys() or any(
            self.settings.get(key) != fingerprint(self.cutoffs[stage])
            for stage, key in limits.items()
        ):
            raise ValueError("inconsistent stage limits")
        if not self.quality_exclusions.keys() <= self.cases.keys():
            raise ValueError("invalid exclusion")
        for key, row in self.cases.items():
            if (
                identifier(key) != key
                or not row.attempts
                or row.attempts[-1].trace_id != row.trace_id
            ):
                raise ValueError("inconsistent attempt")
        valid = {
            key for key, row in self.cases.items() if row.status in COMPLETED_STATUSES
        }
        unanswered = {
            key
            for key, reason in self.quality_exclusions.items()
            if reason == "unanswerable"
        }
        for name, metric in self.metrics.items():
            eligible = (
                unanswered
                if name
                in {"custom.answer.abstention_rate", "custom.answer.wrong_answer_rate"}
                else valid - self.quality_exclusions.keys()
            )
            if (
                metric.unit not in ("ratio", "ms", "count")
                or not metric.case_values.keys() <= valid
                or (
                    metric.unit == "ratio" and not metric.case_values.keys() <= eligible
                )
                or any(
                    value < 0 or (metric.unit == "ratio" and value > 1)
                    for value in metric.case_values.values()
                )
            ):
                raise ValueError("invalid metric")
            if metric.unit != "count" and len(metric.case_values) != metric.n_valid:
                raise ValueError("missing scores")
        return self

    def recorded_targets(self, key: str):
        row = self.cases.get(key)
        if (
            row
            and row.targets
            and row.target_fingerprint
            == row.target_identity(
                self.run_id, self.snapshot_id, self.dataset_hash, key
            )
        ):
            return row.targets
        return None

    @classmethod
    def load(cls, raw: bytes) -> Self:
        data = decode_json(raw)
        if isinstance(data, dict):
            data.pop("comparison", None)
            data.pop("showcase", None)
        return cls.model_validate(data)


def _compare_metric(before: Report, after: Report, key: str, eligible: set[str]):
    schema = after.metrics[key] if key in after.metrics else before.metrics[key]
    missing = MetricResult(
        unit=schema.unit,
        higher_is_better=schema.higher_is_better,
        stage=schema.stage,
        status="skipped",
        reason="not_evaluated",
        value=None,
        n_valid=0,
        case_values={},
    )
    left, right = before.metrics.get(key, missing), after.metrics.get(key, missing)
    a, b = left.case_values, right.case_values
    compatible = not (key in before.metrics and key in after.metrics) or (
        left.unit,
        left.higher_is_better,
        left.stage,
        left.conditions,
    ) == (right.unit, right.higher_is_better, right.stage, right.conditions)
    common = a.keys() & b.keys() & eligible if compatible else set()
    scale = 100 if right.unit == "ratio" else 1
    cases: list[dict] = []
    for case in sorted(common):
        delta = (b[case] - a[case]) * scale
        gain = delta if right.higher_is_better else -delta
        cases.append(
            dict(
                case_id=case,
                baseline_trace_id=before.cases[case].trace_id,
                trace_id=after.cases[case].trace_id,
                baseline=a[case],
                current=b[case],
                delta=delta,
                change="regression"
                if gain < 0
                else "improvement"
                if gain > 0
                else "unchanged",
            )
        )

    def aggregate(metric: MetricResult):
        if not common:
            return None
        values = [metric.case_values[c] for c in common]
        return (
            percentile_99(values)
            if key == "custom.request.latency_p99_ms"
            else fmean(values)
        )

    old, new = aggregate(left), aggregate(right)
    order = ["regression", "improvement", "unchanged"]
    return dict(
        incompatible=None if compatible else "metric_conditions",
        baseline_reason=identifier(left.reason) if left.reason else None,
        current_reason=right.reason,
        baseline_valid=left.n_valid,
        current_valid=right.n_valid,
        common=len(common),
        baseline_only=sorted(a.keys() - b.keys()),
        current_only=sorted(b.keys() - a.keys()),
        baseline=old,
        current=new,
        delta=(new - old) * scale if new is not None and old is not None else None,
        unit="pp" if scale == 100 else right.unit,
        higher_is_better=right.higher_is_better,
        cases=sorted(cases, key=lambda row: order.index(row["change"])),
    )


def compare(before: Report, after: Report, variable: str | None):
    changed = sorted(
        key
        for key in before.settings.keys() | after.settings.keys()
        if before.settings.get(key) != after.settings.get(key)
    )
    changed = [
        name if name in after.settings else "removed_setting" for name in changed
    ]
    incompatible = [name for name in changed if name != variable]
    if before.config_fingerprint != after.config_fingerprint and not set(changed) - {
        "retry"
    }:
        incompatible.append("config_fingerprint")
        changed.append("config_fingerprint")
    for component in sorted(before.components.keys() | after.components.keys()):
        if before.components.get(component) == after.components.get(component):
            continue
        causes = {f"active.{component}"}
        if component == "reranker" and (component in before.components) != (
            component in after.components
        ):
            causes.add("retrieval.reranker.enabled")
        if variable in causes and variable in changed:
            continue
        changed.append(f"components.{component}")
        incompatible.append(f"components.{component}")
    for field in (
        "snapshot_id",
        "metric_version",
        "build_fingerprint",
        "space_id",
        "sparse_fingerprint",
    ):
        if getattr(before, field) != getattr(after, field):
            changed.append(field)
            incompatible.append(field)
    shared = before.cases.keys() & after.cases.keys()
    if before.dataset_hash != after.dataset_hash:
        changed.append("dataset_hash")
    excluded = {}
    for key in sorted(shared):
        old, new = before.cases[key], after.cases[key]
        reasons = [
            name
            for name in ("annotation", "request")
            if getattr(old, name) != getattr(new, name)
        ]
        if reasons:
            excluded[key] = reasons
    eligible = shared - excluded.keys() if not incompatible else set()
    schemas = before.metrics | after.metrics
    return dict(
        baseline_only=sorted(before.cases.keys() - after.cases.keys()),
        current_only=sorted(after.cases.keys() - before.cases.keys()),
        excluded=excluded,
        baseline_issues=before.model_dump(mode="json", include={"issues"})["issues"],
        current_issues=after.model_dump(mode="json", include={"issues"})["issues"],
        baseline_quality_exclusions=before.quality_exclusions,
        baseline_run_id=before.run_id,
        baseline_variant_id=before.variant_id,
        changed=changed,
        incompatible=incompatible,
        variable=variable,
        baseline_total=before.total,
        current_total=after.total,
        new_failures=sorted(
            k
            for k in shared
            if after.cases[k].status in ("error", "timeout")
            and before.cases[k].status not in ("error", "timeout")
        ),
        metrics={
            key: _compare_metric(before, after, key, eligible)
            for key in sorted(schemas)
            if schemas[key].unit != "count"
        },
    )
