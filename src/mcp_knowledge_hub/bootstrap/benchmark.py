import asyncio
import subprocess
from dataclasses import replace
from functools import partial
from pathlib import Path
from uuid import uuid4

from ..application.catalog import Catalog
from ..application.comparison import Attempt, CaseResult, Report, fingerprint
from ..application.dataset import Case, load_dataset
from ..application.retrieval import pin_snapshot
from ..application.stage_results import retained_stages
from ..contracts.evaluation import (
    EvaluationBatch,
    EvaluationSample,
    LatencyConditions,
)
from ..contracts.execution import ContractError, PipelineLink
from ..contracts.storage import Snapshot
from ..infrastructure.workspace import Workspace
from ..observability.events import Subscriber, read_trace
from ..observability.redaction import identifier
from .evaluation import evaluate
from .registry import Registry
from .schema import Config
from .sources import ConfigError


def _settings(value: object, path: str = "") -> dict[str, str]:
    if isinstance(value, dict) and value:
        items = value.items()
    elif isinstance(value, list) and value:
        items = enumerate(value)
    else:
        return {path: fingerprint(value)}
    leaves = {}
    for name, item in items:
        if not path and name not in ("retrieval", "evaluation", "active"):
            leaves[name] = fingerprint(item)
        else:
            leaves.update(_settings(item, f"{path}.{name}" if path else str(name)))
    return leaves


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


def _retrieve(
    case: Case,
    registry: Registry,
    workspace: Workspace,
    snapshot: Snapshot,
    subscribers: tuple[Subscriber, ...],
    run: str,
    variant_id: str,
    retry: bool,
):
    collection = snapshot.build.collection_id
    attempts = []
    while True:
        attempt = len(attempts) + 1
        pipeline = PipelineLink(
            run_id=run,
            parent_run_id=run,
            variant_id=variant_id,
            attempt=attempt,
        )
        result = case.retrieve(
            partial(
                registry.search,
                workspace,
                subscribers=subscribers,
                pipeline=pipeline,
                pinned=snapshot,
            ),
            collection,
        )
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


def benchmark(
    registry: Registry,
    config: Config,
    path: Path,
    manifest: Path | None,
    collection: str,
    subscribers: tuple[Subscriber, ...],
    variant_id: str,
    retry: bool,
    variable: str | None,
):
    run = uuid4().hex
    policy = config.retrieval
    settings = _settings(config.model_dump(mode="json"))
    if variable is not None and (
        variable not in settings
        or not variable.startswith(("retrieval.", "active.", "evaluation."))
    ):
        raise ConfigError(
            "variable", "expected a retrieval, evaluation or active setting"
        )
    if not config.features.observability:
        raise ConfigError("features.observability", "evaluate requires traces")
    cases = {}
    exclusions = {}
    samples = []
    with registry.workspace() as workspace, workspace.lease():
        snapshot = pin_snapshot(workspace, collection, policy.allowed_collections, run)
        if isinstance(snapshot, ContractError):
            return snapshot
        catalog = Catalog(
            workspace.manifest,
            policy.allowed_collections,
            workspace.manifest.interrupted,
        )
        versions = {m.document.source_key: catalog.version(m) for m in snapshot.members}
        if len(versions) != len(snapshot.members):
            raise ConfigError("dataset", "ambiguous source paths")
        dataset = load_dataset(
            path,
            versions=versions,
            manifest=manifest,
            chunk_sets=(m.chunk_set for m in snapshot.members),
        )
        for case in dataset.cases:
            key = identifier(case.id)
            result, attempts = _retrieve(
                case, registry, workspace, snapshot, subscribers, run, variant_id, retry
            )
            reason = attempts[-1].reason
            trace = read_trace(config.workspace, result.trace_id)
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
                tokens_used=0
                if isinstance(result, ContractError)
                else result.tokens_used,
                truncated=any(
                    h.truncated
                    for e in trace.events
                    if e.context
                    for h in e.context.hits
                ),
            )
    batch = EvaluationBatch(
        dataset_hash=dataset.dataset_hash,
        snapshot_id=snapshot.build.generation,
        issues=dataset.issues,
        samples=tuple(samples),
        conditions=LatencyConditions(cache="no_query_cache", warmup=0, concurrency=1),
    )
    metrics = asyncio.run(evaluate(batch, config.evaluation))
    cutoffs = {route.provider: route.top_k for route in policy.routes}
    if len(policy.routes) > 1:
        cutoffs["fusion"] = policy.fusion.top_k
    if policy.reranker.enabled:
        cutoffs["rerank"] = policy.reranker.top_k
    cutoffs["context"] = policy.context.top_k
    issues = {i.line: i for i in dataset.issues}
    return Report(
        run_id=run,
        variant_id=variant_id,
        total=len(samples) + len(issues),
        issues=tuple(
            replace(
                i,
                case_id=identifier(i.case_id) if i.case_id else None,
                reason="invalid_fields" if ":" in i.reason else i.reason,
            )
            for i in issues.values()
        ),
        settings=settings | {"retry": fingerprint(retry)},
        metric_version="custom-1",
        dataset_hash=batch.dataset_hash,
        snapshot_id=batch.snapshot_id,
        build_fingerprint=snapshot.build.build_fingerprint,
        space_id=snapshot.build.space.id,
        sparse_fingerprint=snapshot.sparse_fingerprint,
        git_revision=_revision(),
        components={
            name: fingerprint(
                [
                    c.model_dump(mode="json"),
                    config.models[c.model_ref].model_dump(mode="json")
                    if c.model_ref in config.models
                    else None,
                ]
            )
            for name, c in config.components.items()
        },
        config_fingerprint=config.fingerprint,
        evidence_threshold=config.evaluation.evidence_threshold,
        cutoffs=cutoffs,
        max_tokens=policy.context.max_tokens,
        cases=cases,
        quality_exclusions=exclusions,
        metrics=metrics,
    )
