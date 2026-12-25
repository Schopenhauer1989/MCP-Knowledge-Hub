import argparse
import json
import sys
from threading import Event
from uuid import uuid4

from fastapi import HTTPException, Response

from ..application.catalog import Catalog
from ..application.questions import (
    GenerationFailure,
    Material,
    QuestionSession,
    batch,
    materials,
)
from ..bootstrap import ConfigError, build_llm
from ..bootstrap.schema import Config
from ..contracts import ExecutionContext
from ..contracts.generation import GenerationPrompt
from ..contracts.questions import (
    QuestionPlan,
    QuestionPreview,
    QuestionReport,
    QuestionRequest,
    Questions,
)
from ..infrastructure.workspace import Workspace
from .cli import PROFILE
from .jobs import Management
from .stdio import current_policy


def routes(app: Management):
    active: dict[str, ExecutionContext] = {}

    def status(job_id: str, response: Response, *, cancel: bool):
        response.headers["Cache-Control"] = "no-store"
        with app.jobs.workspace.feedback() as store:
            saved = store.generation(job_id)
            if saved is None:
                raise HTTPException(404, "GENERATION_NOT_FOUND")
            app.jobs.authorize(saved[1].collection)
            report = saved[1]
            if cancel:
                report = report.model_copy(update={"resume": uuid4().hex})
                store.update_generation(report)
                if job_id in active:
                    active[job_id].cancellation.set()
            return report

    @app.get("/api/v1/candidate-generations/{id}")
    def progress(id: str, response: Response) -> QuestionReport:
        return status(id, response, cancel=False)

    @app.delete("/api/v1/candidate-generations/{id}")
    def cancel(id: str, response: Response) -> QuestionReport:
        return status(id, response, cancel=True)

    @app.post("/api/v1/candidate-generations", response_model_exclude_none=True)
    def generate(
        task: QuestionRequest, response: Response
    ) -> QuestionPreview | QuestionReport:
        response.headers["Cache-Control"] = "no-store"
        return run(app.jobs.config, app.jobs.workspace, task, active)


def command(args: argparse.Namespace, config: Config, workspace: Workspace):
    try:
        task = QuestionRequest.model_validate_json(sys.stdin.buffer.read())
        if task.confirm is not None or task.allow_remote:
            raise ValueError
        result = run(
            config,
            workspace,
            task.model_copy(
                update={"confirm": args.confirm, "allow_remote": args.allow_remote}
            ),
            {},
        )
        print(result.model_dump_json(exclude_none=True))
        return 0
    except HTTPException as exc:
        code = exc.detail
    except (ValueError, RecursionError):
        code = "INVALID_ARGUMENT"
    except KeyboardInterrupt:
        code = "CANCELLED"
    print(json.dumps({"code": code}))
    return 1


def run(
    config: Config,
    workspace: Workspace,
    task: QuestionRequest,
    active: dict[str, ExecutionContext],
):
    try:
        llm = build_llm(config)
    except ConfigError:
        raise HTTPException(409, "MODEL_UNAVAILABLE") from None
    assert config.active.llm

    def read():
        try:
            current = current_policy(PROFILE, config)
        except (ValueError, OSError):
            raise PermissionError from None
        Catalog(
            workspace.manifest, config.retrieval.allowed_collections, Event()
        ).authorize(task.collection)
        catalog = Catalog(
            workspace.manifest, current.retrieval.allowed_collections, Event()
        )
        return materials(catalog, task), current.fingerprint

    data, policy = read()

    plan = make_plan(config, task, data)
    session = QuestionSession(workspace, task, plan, config.active.llm, llm, data)

    def recheck():
        if read() != (data, policy):
            raise GenerationFailure("PREVIEW_CHANGED")

    try:
        return session.run(active, policy, recheck)
    except GenerationFailure as exc:
        raise HTTPException(409, str(exc)) from None


def make_plan(
    config: Config,
    task: QuestionRequest,
    data: tuple[Material, ...],
):
    assert config.active.llm
    backend = config.providers.llm[config.active.llm]
    assert backend.model_ref and backend.endpoint
    model = config.models[backend.model_ref]
    budget = config.question_generation
    count = task.count or budget.default_count
    if count > budget.max_count:
        raise HTTPException(422, "SPLIT_TASK")
    material_bytes = sum(len(item.text.encode()) for item in data)
    if material_bytes > budget.input_tokens:
        raise HTTPException(422, "SPLIT_MATERIALS")
    batches = tuple(
        batch(task, data, min(budget.batch_size, count - i), i)
        for i in range(0, count, budget.batch_size)
    )
    spec = None
    if backend.capabilities.structured_output:
        spec = Questions.model_json_schema()
        spec["$defs"]["Citation"]["properties"]["source"]["enum"] = [
            item.source for item in data
        ]
    prompt_bytes = max(
        GenerationPrompt(messages=b.messages, output_schema=spec).prompt_bytes
        for b in batches
    )
    if (
        backend.context_tokens is not None
        and prompt_bytes + budget.output_tokens > backend.context_tokens
    ):
        raise HTTPException(422, "SPLIT_MATERIALS")
    return QuestionPlan(
        context_tokens=backend.context_tokens,
        material_bytes=material_bytes,
        prompt_bytes=prompt_bytes,
        output_schema=json.dumps(spec, ensure_ascii=False) if spec else None,
        input_tokens=budget.input_tokens,
        output_tokens=budget.output_tokens,
        timeout_ms=budget.timeout_ms,
        provider=backend.provider,
        model=model.name,
        revision=model.revision,
        deployment=backend.deployment,
        endpoint=backend.endpoint,
        remote=backend.remote,
        calls=len(batches),
        batches=batches,
        ranges=tuple(item.span for item in data),
    )
