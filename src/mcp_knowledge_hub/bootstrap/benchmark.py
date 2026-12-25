import asyncio
import subprocess
from collections.abc import Callable
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from uuid import uuid4

from ..application.benchmark import AgentRetrieval, run_cases
from ..application.candidates import Candidates
from ..application.catalog import Catalog
from ..application.comparison import Experiment
from ..application.dataset import load_dataset
from ..application.personal import PersonalRun, reload_personal
from ..application.retrieval import pin_snapshot
from ..contracts.execution import ContractError
from ..infrastructure.workspace import Workspace
from ..observability.events import Subscriber, read_trace
from .evaluation import evaluate
from .registry import Registry
from .schema import Config
from .showcase import Selection, ShowcaseReport
from .sources import ConfigError


def _revision() -> str | None:
    root = Path(__file__).resolve().parents[3]
    if not (root / ".git").exists():
        return None
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, stderr=subprocess.DEVNULL, text=True
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def benchmark(
    registry: Registry,
    config: Config,
    path: Path | bytes | PersonalRun,
    manifest: Path | bytes | None,
    collection: str,
    subscribers: tuple[Subscriber, ...],
    variant_id: str,
    retry: bool,
    variable: str | None,
    *,
    selection: Selection | None = None,
    opened: Workspace | None = None,
    progress: Callable[[int], None] | None = None,
    authorized: Callable[[str], bool] | None = None,
):
    run = uuid4().hex
    policy = config.retrieval
    experiment = Experiment.from_config(
        config.model_dump(mode="json"),
        {
            name: [
                component.model_dump(mode="json"),
                config.models[component.model_ref].model_dump(mode="json")
                if component.model_ref in config.models
                else None,
            ]
            for name, component in config.components.items()
        },
        config.fingerprint,
        retry,
    )
    if variable is not None and not experiment.allows(variable):
        raise ConfigError(
            "variable", "expected a retrieval, evaluation or active setting"
        )
    if not config.features.observability:
        raise ConfigError("features.observability", "evaluate requires traces")
    workspace_context = (
        nullcontext(opened) if opened is not None else registry.workspace()
    )
    with workspace_context as workspace, workspace.lease():
        snapshot = pin_snapshot(workspace, collection, policy.allowed_collections, run)
        if isinstance(snapshot, ContractError):
            return snapshot
        catalog = Catalog(
            workspace.manifest,
            policy.allowed_collections,
            workspace.manifest.interrupted,
        )
        versions = (
            (m.document.source_key, catalog.version(m)) for m in snapshot.members
        )

        def authorize_copy():
            if authorized is None or not authorized(collection):
                raise PermissionError

        groups = None
        if isinstance(path, PersonalRun):
            if authorized is None:
                raise PermissionError
            candidates = Candidates(workspace, authorized)
            dataset = path.load(candidates, snapshot)
        elif selection:
            if not isinstance(path, Path) or not isinstance(manifest, Path):
                raise ValueError("missing showcase manifest")
            dataset, groups = selection.load(path, manifest, versions, snapshot.members)
        else:
            dataset = load_dataset(
                path,
                versions=versions,
                manifest=manifest,
                personal=partial(
                    reload_personal, workspace, snapshot, authorize=authorize_copy
                ),
                chunk_sets=(m.chunk_set for m in snapshot.members),
            )

        def ask(workspace, text, collection_id, **kwargs):
            answer = registry.ask_agent(workspace, text, collection_id, **kwargs)
            if isinstance(answer, ContractError):
                return answer
            return AgentRetrieval(
                answer.trace_id,
                answer.retrievals,
                answer.answer,
                answer.decision.degraded,
                config.evaluation.strict_routes,
            )

        result = run_cases(
            dataset,
            snapshot,
            run,
            variant_id,
            retry,
            lambda pipeline, authorize: partial(
                ask
                if config.features.agent and not dataset.personal
                else partial(registry.search, authorize=authorize),
                workspace,
                subscribers=subscribers,
                pipeline=pipeline,
                pinned=snapshot,
            ),
            partial(read_trace, config.workspace),
            progress=progress,
        )
    metrics = asyncio.run(evaluate(result.batch, config.evaluation))
    report = result.report(experiment, metrics, _revision())
    if selection and groups is not None:
        details = asyncio.run(
            selection.summary(
                result.batch, config.evaluation, groups, metrics.keys(), snapshot
            )
        )
        return ShowcaseReport(**report.model_dump(), showcase=details)
    return report
