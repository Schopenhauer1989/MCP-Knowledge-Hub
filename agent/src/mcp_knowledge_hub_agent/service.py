import asyncio
from collections.abc import Callable
from functools import partial
from threading import Event
from uuid import uuid4

from mcp_knowledge_hub.application.retrieval import pin_snapshot, read_evidence
from mcp_knowledge_hub.contracts.answer import AnswerPolicy
from mcp_knowledge_hub.contracts.execution import (
    AgentReason,
    ContractError,
    ExecutionContext,
    PipelineLink,
)
from mcp_knowledge_hub.contracts.generation import BaseLLM
from mcp_knowledge_hub.contracts.query import QueryResult
from mcp_knowledge_hub.contracts.storage import Snapshot
from mcp_knowledge_hub.infrastructure.workspace import Workspace
from mcp_knowledge_hub.observability.events import EventDispatcher

from .answer import AgentTrace, answer
from .runtime import Agent, AgentRequest, Stopped
from .tools import LocalTools, Search


def run_ask(
    workspace: Workspace,
    request: AgentRequest,
    *,
    llm: BaseLLM,
    retrieve: Callable[..., QueryResult | ContractError],
    dispatcher: EventDispatcher,
    policy: AnswerPolicy,
    allowed: list[str] | None,
    authorized: Callable[[str], bool] | None,
    cancellation: Event | None,
    pipeline: PipelineLink | None,
    pinned: Snapshot | None,
):
    run_id = pipeline.run_id if pipeline else uuid4().hex
    trace_id = uuid4().hex
    joined = EventDispatcher(AgentTrace(dispatcher, trace_id))
    versions: set[str] = set()

    def check(name: str):
        if (allowed is not None and name not in allowed) or (
            authorized and not authorized(name)
        ):
            return False
        if versions and workspace.manifest.any_revoked(versions):
            raise Stopped(AgentReason.EVIDENCE_UNAVAILABLE)
        return True

    attempt = 0

    def search(args: Search, context: ExecutionContext):
        nonlocal attempt
        if isinstance(snapshot, ContractError):
            return snapshot
        attempt += 1
        link = PipelineLink(
            run_id=uuid4().hex,
            parent_run_id=run_id,
            attempt=attempt,
            variant_id=pipeline.variant_id
            if pipeline
            else ("initial" if attempt == 1 else "supplement"),
        )
        result = retrieve(
            workspace,
            args.query,
            args.collection_id,
            (),
            cancellation=context.cancellation,
            pipeline=link,
            dispatcher=joined,
            pinned=snapshot,
        )
        if isinstance(result, QueryResult):
            for item in result.context:
                if read_evidence(workspace, item.evidence_id, allowed) != item:
                    raise Stopped(AgentReason.EVIDENCE_UNAVAILABLE)
                versions.add(item.document_version_id)
        return result

    agent = Agent(
        llm,
        {"search_knowledge": LocalTools(workspace, allowed, search)},
        joined,
        check,
        partial(answer, policy=policy),
        cancellation=cancellation,
    )
    with workspace.lease():
        snapshot = pin_snapshot(
            workspace, request.collection_id, allowed, trace_id, pinned
        )
        context = ExecutionContext(
            trace_id=trace_id,
            run_id=run_id,
            snapshot_id=None
            if isinstance(snapshot, ContractError)
            else snapshot.build.generation,
        )
        return asyncio.run(agent.run(request, context))
