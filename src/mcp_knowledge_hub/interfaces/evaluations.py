import json
from functools import partial

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field, PositiveInt

from ..application.candidates import Candidates
from ..application.catalog import PublishedSnapshot, Unavailable
from ..application.comparison import Report, compare
from ..application.dataset import load_dataset
from ..application.feedback import FeedbackConflict
from ..application.personal import (
    ExportFile,
    ExportPreview,
    PersonalRun,
    export,
    reload_personal,
)
from ..application.run_diagnosis import Failure, RunDiagnosis, diagnose_run
from ..bootstrap.benchmark import benchmark
from ..bootstrap.showcase import Selection
from ..contracts.dataset import DatasetIssue
from ..contracts.execution import ContractError
from ..contracts.storage import JobCancelled
from .documents import SelectedEvidence, select
from .documents import Selection as EvidenceSelection
from .jobs import Job, Jobs, Management, Submitted
from .mcp import Input


class EvaluationOptions(Input):
    collection: str
    top_k: PositiveInt | None = None
    variant_id: str = Field(default="default", pattern="^[a-zA-Z0-9_-]{1,64}$")


class EvaluationRequest(EvaluationOptions):
    dataset: str = Field(max_length=4 * 1024 * 1024)
    manifest: str | None = None


class PersonalSelection(Input):
    collection: str
    case_ids: list[str] | None = Field(default=None, min_length=1)

    @property
    def selection(self):
        return tuple(self.case_ids) if self.case_ids else None


class PersonalEvaluation(EvaluationOptions, PersonalSelection):
    pass


class PersonalExport(PersonalSelection):
    confirm: str | None = None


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


def run(
    jobs: Jobs,
    job: Job,
    request: EvaluationRequest | PersonalEvaluation,
    personal: PersonalRun | None,
):
    registry, config = jobs.registry.with_context_limit(
        request.top_k or jobs.config.retrieval.context.top_k
    )

    def progress(count: int):
        if job.cancellation.is_set():
            raise JobCancelled
        job.evaluated = count
        jobs.authorize(request.collection)

    progress(0)
    manifest = None
    if isinstance(request, EvaluationRequest):
        dataset = request.dataset.encode()
        if request.manifest:
            manifest = request.manifest.encode()
    else:
        assert personal is not None
        dataset = personal
    report = benchmark(
        registry,
        config,
        dataset,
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
    def enqueue(request: EvaluationRequest | PersonalEvaluation):
        if request.top_k and request.top_k > app.jobs.config.retrieval.context.top_k:
            raise HTTPException(422, "INVALID_ARGUMENT")
        personal = None
        if isinstance(request, PersonalEvaluation):
            personal = PersonalRun.prepare(
                Candidates(app.jobs.workspace, app.jobs.authorized),
                request.collection,
                request.selection,
            )
        return app.jobs.enqueue(
            request.collection, lambda job: run(app.jobs, job, request, personal)
        )

    @app.post("/api/v1/evaluations", status_code=202)
    def evaluate(request: EvaluationRequest) -> Submitted:
        return enqueue(request)

    @app.post("/api/v1/tuning-set/evaluate", status_code=202)
    def evaluate_personal(request: PersonalEvaluation) -> Submitted:
        return enqueue(request)

    @app.post("/api/v1/tuning-set/export", response_model_exclude_none=True)
    def export_personal(
        request: PersonalExport, response: Response
    ) -> ExportPreview | ExportFile:
        response.headers["Cache-Control"] = "no-store"
        try:
            return export(
                Candidates(app.jobs.workspace, app.jobs.authorized),
                request.collection,
                request.selection,
                request.confirm,
            )
        except FeedbackConflict as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get("/api/v1/evaluations/{id}")
    def report(id: str) -> Report:
        if id not in app.jobs.reports:
            raise HTTPException(404, "EVALUATION_NOT_FOUND")
        collection, record = app.jobs.reports[id]
        app.jobs.authorize(collection)
        return record

    @app.get("/api/v1/evaluations/{id}/diagnosis")
    def diagnosis(
        id: str,
        response: Response,
        stage: Failure | None = None,
        case_id: str | None = None,
    ) -> RunDiagnosis:
        response.headers["Cache-Control"] = "no-store"
        record = report(id)
        with app.jobs.workspace.lease():
            published = app.jobs.workspace.manifest.published_members(
                record.snapshot_id
            )
            result = diagnose_run(
                record,
                app.jobs.config.workspace,
                published[1] if published else (),
                stage,
                case_id,
            )
            app.jobs.authorize(app.jobs.reports[id][0])
            return result

    @app.get("/api/v1/evaluations/{id}/originals")
    def originals(id: str, case_id: str, response: Response) -> SelectedEvidence:
        response.headers["Cache-Control"] = "no-store"
        record = report(id)
        targets = record.recorded_targets(case_id)
        if not targets or not targets.ranges:
            raise Unavailable
        with app.jobs.workspace.lease():
            catalog = app.jobs.catalog()
            published = catalog.manifest.published_members(record.snapshot_id)
            if not published or published[0] != app.jobs.reports[id][0]:
                raise Unavailable
            collection, members = published
            snapshot = PublishedSnapshot(collection, record.snapshot_id, members)
            selection = EvidenceSelection(ranges=list(targets.ranges))
            result = select(catalog, snapshot, selection)
            catalog.verify_delivery(members, app.jobs.authorized)
            return result

    @app.get("/api/v1/evaluations/{id}/compare")
    def comparison(id: str, baseline: str) -> Comparison:
        return Comparison.model_validate(
            compare(report(baseline), report(id), "retrieval.context.top_k")
        )


def diagnose_command(args, root, workspace, catalog, authorized):
    try:
        report = Report.load(args.report.read_bytes())
    except (ValueError, RecursionError, OSError):
        print(json.dumps({"error": "invalid evaluation report"}))
        return 2
    published = workspace.manifest.published_members(report.snapshot_id)
    if published:
        catalog.authorize(published[0])
    elif catalog.allowed is not None:
        raise PermissionError
    members = published[1] if published else ()
    versions = ((m.document.source_key, catalog.version(m)) for m in members)
    dataset = None
    try:
        if args.dataset:
            snapshot = (
                workspace.manifest.active_snapshot(published[0]) if published else None
            )
            dataset = load_dataset(
                args.dataset,
                versions=versions,
                manifest=args.manifest,
                chunk_sets=(m.chunk_set for m in members),
                personal=partial(reload_personal, workspace, snapshot)
                if snapshot and snapshot.build.generation == report.snapshot_id
                else None,
            )
        if args.showcase:
            path, manifest, selection = Selection.open(
                root, args.showcase, args.source_lang
            )
            dataset, _ = selection.load(path, manifest, versions, members)
    except (ValueError, RecursionError, OSError, Unavailable):
        dataset = None
    result = diagnose_run(report, root, members, args.stage, args.case_id, dataset)
    if published and not authorized(published[0]):
        raise PermissionError
    print(result.model_dump_json())
    return 0
