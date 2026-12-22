import asyncio
import json

import pytest
from mcp_knowledge_hub_agent.runtime import (
    Agent,
    AgentRequest,
    AgentRun,
    Limits,
    tool_loop,
)
from mcp_knowledge_hub_agent.tools import (
    GetChunk,
    ListCollections,
    ReadDocument,
    Search,
    ToolResult,
)

from mcp_knowledge_hub.contracts.documents import SourceRange
from mcp_knowledge_hub.contracts.execution import ContractError, ExecutionContext
from mcp_knowledge_hub.contracts.generation import (
    Capabilities,
    GenerationOptions,
    GenerationRequest,
    GenerationResult,
    Message,
    ToolCall,
    Usage,
)
from mcp_knowledge_hub.contracts.query import Candidate, ContextItem, QueryResult
from mcp_knowledge_hub.observability.events import EventDispatcher


def reply(*calls: ToolCall):
    return GenerationResult(
        text="done" if not calls else "hidden diagnostic",
        tool_calls=calls,
        finish_reason="tool_calls" if calls else "stop",
        provider_request_id="hidden provider",
    )


class Model:
    def __init__(self, *responses: GenerationResult):
        self.responses = iter(responses)
        self.requests: list[GenerationRequest] = []

    def capabilities(self):
        return Capabilities(tools=True)

    async def generate(self, request: GenerationRequest):
        self.requests.append(request)
        return next(self.responses)


class Knowledge:
    def __init__(self):
        self.calls = []

    async def execute(
        self, args, context: ExecutionContext
    ) -> ToolResult | ContractError:
        self.calls.append(args)
        if isinstance(args, ListCollections):
            return ("docs",)
        if isinstance(args, GetChunk):
            return "Ile"
        if isinstance(args, ReadDocument):
            return "Seine"
        return QueryResult(
            trace_id="hidden trace",
            snapshot_id="s",
            status="success",
            candidates=(
                Candidate(
                    chunk_id="hidden candidate",
                    route_ranks={"dense": 1},
                    scores={"dense": 1.0},
                    stage_rank=1,
                ),
            ),
            warnings=("hidden warning",),
            context=(
                ContextItem(
                    collection_id="docs",
                    evidence_id="e",
                    title="hidden title",
                    document_version_id="v",
                    chunk_ids=("c",),
                    text="Paris",
                    truncated=False,
                    source_ranges=(SourceRange(start=0, end=5, block_id="b"),),
                ),
            ),
        )


def test_local_search_supplies_only_visible_evidence_to_the_model():
    model, knowledge = Model(reply()), Knowledge()
    agent = Agent(
        model,
        {"search_knowledge": knowledge},
        EventDispatcher(lambda _: None),
        {"docs"}.__contains__,
        tool_loop,
    )
    result = asyncio.run(
        agent.run(
            AgentRequest(question="capital?", collection_id="docs"),
            ExecutionContext(trace_id="r"),
        )
    )
    assert result == reply()
    assert knowledge.calls == [Search(query="capital?", collection_id="docs")]
    (request,) = model.requests
    assert "capital?" in str(request.messages)
    assert "docs" in str(request.messages)
    assert "Paris" in str(request.messages)
    assert "hidden" not in str(request.messages)
    assert [spec.name for spec in request.tool_specs] == ["search_knowledge"]


def call(name, **args):
    return ToolCall(id="hidden id", name=name, arguments=json.dumps(args))


TOOLS = ("search_knowledge", "get_chunk", "read_document", "list_collections")
CHUNK = call("get_chunk", collection_id="docs", chunk_id="c", max_chars=3)
READ = call(
    "read_document", collection_id="docs", document_version_id="v", start=5, end=10
)
MORE = call("search_knowledge", collection_id="docs", query="hidden refinement")


def test_requested_reads_use_local_hooks_and_summary_only():
    model, knowledge = (
        Model(reply(call("list_collections"), MORE, CHUNK, READ), reply()),
        Knowledge(),
    )
    agent = Agent(
        model,
        dict.fromkeys(TOOLS, knowledge),
        EventDispatcher(lambda _: None),
        {"docs"}.__contains__,
        tool_loop,
    )
    result = asyncio.run(
        agent.run(
            AgentRequest(question="capital?", collection_id="docs"),
            ExecutionContext(trace_id="r"),
        )
    )
    assert result == reply()
    assert [type(args) for args in knowledge.calls] == [
        Search,
        ListCollections,
        Search,
        GetChunk,
        ReadDocument,
    ]
    messages = str(model.requests[1].messages)
    assert "Ile" in messages and "Seine" in messages and "docs" in messages
    assert "hidden" not in messages


@pytest.mark.parametrize(
    "requested,expected",
    [
        (call("unknown"), "TOOL_DENIED"),
        (call("delete"), "TOOL_DENIED"),
        (
            call("search_knowledge", collection_id="other", query="query"),
            "ACCESS_DENIED",
        ),
        (
            call("search_knowledge", collection_id="docs", query="query", filters={}),
            "INVALID_ARGUMENT",
        ),
        (
            call("get_chunk", collection_id="docs", chunk_id="other", max_chars=2),
            "ACCESS_DENIED",
        ),
        (
            call("get_chunk", collection_id="docs", chunk_id="c", max_chars="2"),
            "INVALID_ARGUMENT",
        ),
        (
            call(
                "read_document",
                collection_id="docs",
                document_version_id="other",
                start=0,
                end=2,
            ),
            "ACCESS_DENIED",
        ),
        (
            call(
                "read_document",
                collection_id="docs",
                document_version_id="v",
                start=0,
                end=4097,
            ),
            "INVALID_ARGUMENT",
        ),
        (ToolCall(id="i", name="list_collections", arguments="[]"), "INVALID_ARGUMENT"),
    ],
)
def test_read_policy_is_checked_before_execution(requested: ToolCall, expected):
    model, knowledge = Model(reply(requested)), Knowledge()
    agent = Agent(
        model,
        dict.fromkeys((*TOOLS, "delete"), knowledge),
        EventDispatcher(lambda _: None),
        {"docs"}.__contains__,
        tool_loop,
    )
    result = asyncio.run(
        agent.run(
            AgentRequest(question="capital?", collection_id="docs"),
            ExecutionContext(trace_id="r"),
        )
    )
    assert isinstance(result, ContractError) and result.code == expected
    assert knowledge.calls == [Search(query="capital?", collection_id="docs")]


@pytest.mark.parametrize(
    "limits,calls,code,count",
    [
        (Limits(), (MORE, MORE), "SEARCH_LIMIT", 2),
        (Limits(searches=1), (MORE,), "SEARCH_LIMIT", 1),
        (Limits(tools=2), (CHUNK, READ), "TOOL_LIMIT", 2),
        (Limits(text_chars=12), (CHUNK, READ), "TEXT_LIMIT", 2),
        (Limits(text_chars=7), (CHUNK,), "TEXT_LIMIT", 1),
    ],
)
def test_first_search_and_replays_do_not_grant_fresh_tool_or_text_budget(
    limits, calls, code, count
):
    model, knowledge = Model(reply(*calls)), Knowledge()
    agent = Agent(
        model,
        dict.fromkeys(TOOLS, knowledge),
        EventDispatcher(lambda _: None),
        {"docs"}.__contains__,
        tool_loop,
        limits,
    )
    request = AgentRequest(question="capital?", collection_id="docs")
    context = ExecutionContext(trace_id="r")
    result = asyncio.run(agent.run(request, context))
    assert isinstance(result, ContractError) and result.code == code
    again = asyncio.run(agent.run(request, context))
    assert isinstance(again, ContractError) and again.code == "REPLAY"
    replay = AgentRequest.model_validate_json(request.model_dump_json())
    rebuilt = asyncio.run(agent.run(replay, context))
    assert isinstance(rebuilt, ContractError) and rebuilt.code == "REPLAY"
    assert len(knowledge.calls) == count and len(model.requests) == 1


def test_rebuilding_agent_does_not_reset_execution_budget():
    model, knowledge = Model(reply(MORE), reply(), reply(MORE), reply()), Knowledge()
    events = []
    dispatcher = EventDispatcher(events.append)
    request = AgentRequest(question="capital?", collection_id="docs")
    context = ExecutionContext(trace_id="root", run_id="run")

    def invoke(execution):
        agent = Agent(
            model,
            dict.fromkeys(TOOLS, knowledge),
            dispatcher,
            {"docs"}.__contains__,
            tool_loop,
        )
        return asyncio.run(agent.run(request, execution))

    assert invoke(context) == reply()
    for replay in (
        context,
        ExecutionContext.model_validate_json(context.model_dump_json()),
    ):
        error = invoke(replay)
        assert isinstance(error, ContractError) and error.code == "REPLAY"
    assert len(knowledge.calls) == len(model.requests) == 2
    assert [e.kind for e in events if e.stage == "agent"] == ["start", "success"]


async def assess_then_answer(run: AgentRun, first: QueryResult):
    request = GenerationRequest(
        messages=(Message(role="user", content=first.context[0].text),),
        model_alias="test",
        generation_options=GenerationOptions(max_tokens=1024),
        context=run.context,
        timeout_ms=60000,
    )
    await run.model("assess").generate(request)
    return await run.model("generate").generate(request)


@pytest.mark.parametrize(
    "limits,expected,count",
    [
        (Limits(rounds=1), "ROUND_LIMIT", 1),
        (Limits(tokens=1), "TOKEN_LIMIT", 0),
        (Limits(tokens=512), "TOKEN_LIMIT", 1),
    ],
)
def test_assessment_and_output_share_the_same_model_budget(limits, expected, count):
    events = []
    model = Model(
        reply().model_copy(update={"usage": Usage(input_tokens=480, output_tokens=8)}),
        reply(),
    )
    agent = Agent(
        model,
        {"search_knowledge": Knowledge()},
        EventDispatcher(events.append),
        {"docs"}.__contains__,
        assess_then_answer,
        limits,
    )
    result = asyncio.run(
        agent.run(
            AgentRequest(question="capital?", collection_id="docs"),
            ExecutionContext(trace_id="r"),
        )
    )
    assert isinstance(result, ContractError) and result.code == expected
    assert len(model.requests) == count
    assert (
        len(
            [
                e
                for e in events
                if e.stage in ("assess", "generate") and e.kind == "start"
            ]
        )
        == count
    )
    assert all(r.generation_options.max_tokens < limits.tokens for r in model.requests)


@pytest.mark.parametrize("outcome", ["success", "failed"])
def test_run_and_child_events_pair_and_exclude_raw_arguments_and_failures(outcome):
    events = []

    class Fault(Knowledge):
        async def execute(self, args, context: ExecutionContext):
            if self.calls and outcome == "failed":
                raise RuntimeError("hidden error")
            return await super().execute(args, context)

    agent = Agent(
        Model(reply(MORE), reply()),
        {"search_knowledge": Fault()},
        EventDispatcher(events.append),
        {"docs"}.__contains__,
        tool_loop,
    )
    result = asyncio.run(
        agent.run(
            AgentRequest(question="capital?", collection_id="docs"),
            ExecutionContext(trace_id="r", run_id="run"),
        )
    )
    assert isinstance(result, ContractError) == (outcome == "failed")
    assert {(event.trace_id, event.run_id) for event in events} == {("r", "run")}
    assert events[-1].kind == outcome
    assert events[-1].agent.reason == (
        "TOOL_FAILED" if outcome == "failed" else "COMPLETE"
    )
    assert events[-1].agent.searches == 2
    assert [event.stage for event in events if event.kind == "start"] == (
        ["agent", "search_knowledge", "tool_loop", "search_knowledge"]
        + ([] if outcome == "failed" else ["tool_loop"])
    )
    for key in {event.span_id for event in events}:
        start, end = [event for event in events if event.span_id == key]
        assert start.kind == "start" and end.kind in {"success", "failed"}
    assert "hidden" not in str(events) and "Paris" not in str(events)


@pytest.mark.parametrize("stage", ["search_knowledge", "assess", "generate"])
@pytest.mark.parametrize("action", ["timeout", "cancelled", "task"])
def test_stop_during_an_await_leaves_paired_events_and_no_followup(stage, action):
    async def scenario():
        entered = asyncio.Event()
        calls = []
        events = []

        async def wait(here):
            calls.append(here)
            if here == stage:
                entered.set()
                await asyncio.Event().wait()

        class WaitingModel(Model):
            async def generate(self, request):
                await wait("generate" if self.requests else "assess")
                return await super().generate(request)

        class WaitingSearch(Knowledge):
            async def execute(self, args, context):
                await wait("search_knowledge")
                return await super().execute(args, context)

        context = ExecutionContext(trace_id="r")
        agent = Agent(
            WaitingModel(reply(), reply()),
            {"search_knowledge": WaitingSearch()},
            EventDispatcher(events.append),
            {"docs"}.__contains__,
            assess_then_answer,
            Limits(timeout_ms=75 if action == "timeout" else 500),
        )
        task = asyncio.create_task(
            agent.run(AgentRequest(question="capital?", collection_id="docs"), context)
        )
        await asyncio.wait_for(entered.wait(), 1)
        if action == "task":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            if action == "cancelled":
                context.cancellation.set()
            result = await asyncio.wait_for(task, 1)
            assert isinstance(result, ContractError) and result.code == action.upper()
        reason = "timeout" if action == "timeout" else "cancelled"
        assert calls[-1] == stage
        assert [(e.stage, e.kind) for e in events[-2:]] == [
            (stage, reason),
            ("agent", reason),
        ]
        assert events[-1].agent.reason == reason.upper()
        assert context.cancellation.is_set()

    asyncio.run(scenario())


def test_local_tools_read_a_published_version_without_transport(tmp_path):
    from mcp_knowledge_hub_agent.tools import LocalTools

    from mcp_knowledge_hub.bootstrap import Registry
    from tests.test_ingest_cache import profile

    async def scenario():
        context = ExecutionContext(trace_id="local")
        source = tmp_path / "place.txt"
        source.write_text("Paris by the Seine")
        with Registry(profile(tmp_path)) as registry, registry.workspace() as workspace:
            registry.ingest(workspace, source, "docs")

            def search(args: Search, context: ExecutionContext):
                return registry.search(
                    workspace,
                    args.query,
                    args.collection_id,
                    cancellation=context.cancellation,
                )

            tools = LocalTools(workspace, ["docs"], search)
            assert await tools.execute(ListCollections(), context) == ("docs",)
            result = await tools.execute(
                Search(collection_id="docs", query="Paris"), context
            )
            assert isinstance(result, QueryResult)
            (item,) = result.context
            chunk = GetChunk(
                collection_id="docs", chunk_id=item.chunk_ids[0], max_chars=5
            )
            assert await tools.execute(chunk, context) == "Paris"
            read = ReadDocument(
                collection_id="docs",
                document_version_id=item.document_version_id,
                start=13,
                end=18,
            )
            assert await tools.execute(read, context) == "Seine"

    asyncio.run(scenario())


def test_pre_cancelled_request_still_has_a_terminal_event():
    model, knowledge = Model(reply()), Knowledge()
    events = []
    context = ExecutionContext(trace_id="r")
    context.cancellation.set()
    agent = Agent(
        model,
        {"search_knowledge": knowledge},
        EventDispatcher(events.append),
        {"docs"}.__contains__,
        tool_loop,
    )
    result = asyncio.run(
        agent.run(AgentRequest(question="q", collection_id="docs"), context)
    )
    assert isinstance(result, ContractError) and result.code == "CANCELLED"
    assert not model.requests and not knowledge.calls
    assert [(e.stage, e.kind) for e in events] == [
        ("agent", "start"),
        ("agent", "cancelled"),
    ]


@pytest.mark.parametrize("stage,code", [("search", "CANCELLED"), ("model", "TIMEOUT")])
def test_returned_provider_stops_keep_their_public_reason(stage, code):
    events = []
    failure = ContractError(
        code=code,
        trace_id="hidden",
        stage="hidden",
        safe_message="hidden",
        retryable=False,
    )

    class StopTool(Knowledge):
        async def execute(self, args, context):
            return (
                failure if stage == "search" else await super().execute(args, context)
            )

    class StopModel:
        def capabilities(self):
            return Capabilities(tools=True)

        async def generate(self, request):
            return failure

    agent = Agent(
        StopModel(),
        {"search_knowledge": StopTool()},
        EventDispatcher(events.append),
        {"docs"}.__contains__,
        tool_loop,
    )
    result = asyncio.run(
        agent.run(
            AgentRequest(question="q", collection_id="docs"),
            ExecutionContext(trace_id="r"),
        )
    )
    assert isinstance(result, ContractError) and result.code == code
    assert [e.kind for e in events[-2:]] == [code.lower()] * 2
    assert "hidden" not in str((events, result))


def test_strategy_error_translation_cannot_resume_after_a_model_budget_stop():
    async def translates_error(run: AgentRun, first: QueryResult):
        try:
            return await assess_then_answer(run, first)
        except Exception:
            await run.search("must not execute")
            return ContractError(
                code="GENERATION_FAILED",
                stage="generation",
                retryable=False,
                safe_message="failed",
                trace_id="r",
            )

    events = []
    knowledge = Knowledge()
    agent = Agent(
        Model(reply()),
        {"search_knowledge": knowledge},
        EventDispatcher(events.append),
        {"docs"}.__contains__,
        translates_error,
        Limits(rounds=1),
    )
    result = asyncio.run(
        agent.run(
            AgentRequest(question="q", collection_id="docs"),
            ExecutionContext(trace_id="r"),
        )
    )
    assert isinstance(result, ContractError) and result.code == "ROUND_LIMIT"
    assert len(knowledge.calls) == 1
    assert events[-1].agent.reason == "ROUND_LIMIT"


def test_changing_registration_during_the_request_cannot_expand_its_allowlist():
    knowledge = Knowledge()
    tools = {"search_knowledge": knowledge}

    class RegisterWhileAnswering(Model):
        async def generate(self, request):
            tools["get_chunk"] = knowledge
            return await super().generate(request)

    agent = Agent(
        RegisterWhileAnswering(reply(CHUNK), reply()),
        tools,
        EventDispatcher(lambda _: None),
        {"docs"}.__contains__,
        tool_loop,
    )
    result = asyncio.run(
        agent.run(
            AgentRequest(question="q", collection_id="docs"),
            ExecutionContext(trace_id="r"),
        )
    )
    assert isinstance(result, ContractError) and result.code == "TOOL_DENIED"
    assert knowledge.calls == [Search(collection_id="docs", query="q")]
