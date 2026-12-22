from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException
from pydantic import BaseModel, Field, PositiveInt

from ..application.comparison import Report, compare
from ..bootstrap.benchmark import benchmark
from ..contracts.dataset import DatasetIssue
from ..contracts.execution import ContractError
from ..contracts.storage import JobCancelled
from .jobs import Job, Jobs, Management, Submitted
from .mcp import Input


class EvaluationRequest(Input):
    collection: str
    dataset: str = Field(max_length=4 * 1024 * 1024)
    manifest: str | None = None
    top_k: PositiveInt | None = None
    variant_id: str = Field(default="default", pattern="^[a-zA-Z0-9_-]{1,64}$")


class Change(BaseModel):
    case_id: str
    baseline_trace_id: str
    trace_id: str
    baseline: float
    current: float
    delta: float
    change: str


class MetricComparison(BaseModel):
    incompatible: str | None
    baseline_reason: str | None
    current_reason: str | None
    baseline_valid: int
    current_valid: int
    common: int
    baseline_only: list[str]
    current_only: list[str]
    baseline: float | None
    current: float | None
    delta: float | None
    unit: str
    higher_is_better: bool
    cases: list[Change]


class Comparison(BaseModel):
    baseline_only: list[str]
    current_only: list[str]
    excluded: dict[str, list[str]]
    baseline_issues: list[DatasetIssue]
    current_issues: list[DatasetIssue]
    baseline_quality_exclusions: dict[str, str]
    baseline_run_id: str
    baseline_variant_id: str
    changed: list[str]
    incompatible: list[str]
    variable: str
    baseline_total: int
    current_total: int
    new_failures: list[str]
    metrics: dict[str, MetricComparison]


def run(jobs: Jobs, job: Job, request: EvaluationRequest):
    registry, config = jobs.registry.with_context_limit(
        request.top_k or jobs.config.retrieval.context.top_k
    )

    def progress(count: int):
        if job.cancellation.is_set():
            raise JobCancelled
        job.evaluated = count
        jobs.authorize(request.collection)

    progress(0)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "dataset.jsonl"
        path.write_text(request.dataset)
        manifest = None
        if request.manifest:
            manifest = Path(directory) / "manifest.json"
            manifest.write_text(request.manifest)
        report = benchmark(
            registry,
            config,
            path,
            manifest,
            request.collection,
            (),
            request.variant_id,
            False,
            None,
            opened=jobs.workspace,
            progress=progress,
        )
    progress(job.evaluated)
    if isinstance(report, ContractError):
        job.error_code = report.code
        job.status = "failed"
        return
    jobs.reports[report.run_id] = (request.collection, report)
    job.evaluation_id = report.run_id
    job.status = "succeeded"


def routes(app: Management):
    @app.post("/api/v1/evaluations", status_code=202)
    def evaluate(request: EvaluationRequest) -> Submitted:
        if request.top_k and request.top_k > app.jobs.config.retrieval.context.top_k:
            raise HTTPException(422, "INVALID_ARGUMENT")
        return app.jobs.enqueue(
            request.collection, lambda job: run(app.jobs, job, request)
        )

    @app.get("/api/v1/evaluations/{id}")
    def report(id: str) -> Report:
        if id not in app.jobs.reports:
            raise HTTPException(404, "EVALUATION_NOT_FOUND")
        collection, record = app.jobs.reports[id]
        app.jobs.authorize(collection)
        return record

    @app.get("/api/v1/evaluations/{id}/compare")
    def comparison(id: str, baseline: str) -> Comparison:
        return Comparison.model_validate(
            compare(report(baseline), report(id), "retrieval.context.top_k")
        )
