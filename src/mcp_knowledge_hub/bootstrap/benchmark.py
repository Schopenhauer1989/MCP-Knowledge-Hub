import asyncio
import json
import subprocess
from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from ..application.catalog import Catalog
from ..application.comparison import Attempt, CaseResult, Report
from ..application.dataset import load_dataset
from ..application.retrieval import pin_snapshot
from ..application.stage_results import retained_stages
from ..contracts.evaluation import (
    EvaluationBatch,
    EvaluationSample,
    LatencyConditions,
)
from ..contracts.execution import ContractError, PipelineLink
from ..observability.events import Subscriber, read_trace
from ..observability.redaction import identifier
from .evaluation import evaluate
from .registry import Registry
from .schema import Config


def _digest(value: object) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _settings(value: object, path: str = "") -> dict[str, str]:
    if isinstance(value, dict) and value:
        items = value.items()
    elif isinstance(value, list) and value:
        items = enumerate(value)
    else:
        return {path: _digest(value)}
    leaves = {}
    for name, item in items:
        if not path and name not in ("retrieval", "evaluation", "active"):
            leaves[name] = _digest(item)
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
        raise ValueError("unknown variable")
    if not config.features.observability:
        raise ValueError("trace required")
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
            raise ValueError("ambiguous source")
        dataset = load_dataset(
            path,
            versions=versions,
            manifest=manifest,
            chunk_sets=(m.chunk_set for m in snapshot.members),
        )
        for case in dataset.cases:
            key = identifier(case.id)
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
                    break
            trace = read_trace(config.workspace, result.trace_id)
            if not trace.events:
                raise ValueError("trace unavailable")
            if not reason:
                reason = next((e.error.code for e in trace.events if e.error), None)
            stages = retained_stages(trace)
            sample = EvaluationSample(
                case_id=key,
                query=case.query,
                annotation=case.annotation,
                stages=stages,
                status="timeout"
                if isinstance(result, ContractError) and reason == "TIMEOUT"
                else "error"
                if isinstance(result, ContractError)
                else "degraded"
                if result.status == "degraded"
                else "success",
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
                request=_digest(
                    [case.query, case.user_filters.model_dump(mode="json")]
                ),
                annotation=_digest(case.annotation.model_dump(mode="json")),
                status=sample.status,
                reason=reason,
                attempts=tuple(attempts),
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
        conditions=LatencyConditions(warmup=0, concurrency=1),
    )
    metrics = asyncio.run(evaluate(batch, config.evaluation))
    cutoffs = {route.provider: route.top_k for route in policy.routes}
    if len(policy.routes) > 1:
        cutoffs["fusion"] = policy.fusion.top_k
    if policy.reranker.enabled:
        cutoffs["rerank"] = policy.reranker.top_k
    cutoffs["context"] = policy.context.top_k
    return Report(
        run_id=run,
        variant_id=variant_id,
        total=len(samples) + len({i.line for i in dataset.issues}),
        issues=tuple(
            replace(
                i,
                case_id=identifier(i.case_id) if i.case_id else None,
                reason="invalid_fields" if ":" in i.reason else i.reason,
            )
            for i in {i.line: i for i in dataset.issues}.values()
        ),
        settings=settings | {"retry": _digest(retry)},
        metric_version="custom-1",
        dataset_hash=batch.dataset_hash,
        snapshot_id=batch.snapshot_id,
        build_fingerprint=snapshot.build.build_fingerprint,
        space_id=snapshot.build.space.id,
        sparse_fingerprint=snapshot.sparse_fingerprint,
        git_revision=_revision(),
        components={
            name: _digest(c.model_dump(mode="json"))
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
