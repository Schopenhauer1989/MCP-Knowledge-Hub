from dataclasses import dataclass
from hashlib import sha256
from threading import Lock

from pydantic import TypeAdapter

from mcp_knowledge_hub.application.answer import generate_answer
from mcp_knowledge_hub.contracts.answer import AnswerPolicy, Citation
from mcp_knowledge_hub.contracts.execution import (
    AgentDecision,
    AgentReason,
    ContractError,
    TraceEvent,
)
from mcp_knowledge_hub.contracts.generation import (
    GenerationOptions,
    GenerationRequest,
    Message,
)
from mcp_knowledge_hub.contracts.query import QueryResult, QueryText
from mcp_knowledge_hub.observability.events import EventDispatcher

from .policy import Assessment, LLMAssessor, assess_evidence
from .runtime import AgentRun

QUERY = TypeAdapter(QueryText)


class AgentTrace:
    def __init__(self, dispatcher: EventDispatcher, trace_id: str):
        self.dispatcher = dispatcher
        self.trace_id = trace_id
        self.lock = Lock()
        self.search_span = None
        self.seq = 0
        self.incomplete = False
        self.closed = False

    def __call__(self, event: TraceEvent):
        with self.lock:
            if self.closed and event.stage != "agent":
                return
            self.seq += 1
            if event.stage == "search_knowledge":
                self.search_span = event.span_id
            if event.stage == "agent" and event.kind != "start":
                self.closed = True
            parent = event.parent_span_id
            if event.pipeline_trace_id and not parent:
                parent = self.search_span
            self.incomplete = not self.dispatcher.publish(
                event.model_copy(
                    update={
                        "trace_id": self.trace_id,
                        "seq": self.seq,
                        "parent_span_id": parent,
                        "incomplete": self.incomplete or event.incomplete,
                    }
                )
            )


@dataclass(frozen=True)
class AgentAnswer:
    trace_id: str
    decision: Assessment
    answer: str | None
    citations: tuple[Citation, ...]
    retrievals: tuple[QueryResult, ...]


def _normalize(text: str):
    return " ".join(text.casefold().split())


async def answer(run: AgentRun, first: QueryResult, *, policy: AnswerPolicy):
    request = run.request

    async def judge(messages: tuple[Message, ...]):
        result = await run.model("assess").generate(
            GenerationRequest(
                messages=messages,
                model_alias=request.model_alias,
                generation_options=GenerationOptions(max_tokens=2048),
                timeout_ms=run.limits.timeout_ms,
                context=run.context,
            )
        )
        if isinstance(result, ContractError):
            return result
        if result.tool_calls or result.finish_reason != "stop":
            run.stop(AgentReason.MODEL_FAILED)
        return result.text

    retrievals = [first]
    evidence = first.context
    stop = None
    while True:
        with run.span("decision", AgentReason.ERROR):
            decision = await assess_evidence(
                request.question, evidence, assessor=LLMAssessor(judge), policy=policy
            )
            query = decision.suggested_query
            run.decision = AgentDecision(
                status=decision.status,
                degraded=run.decision.degraded or decision.degraded,
                gaps=tuple(
                    sha256(gap.encode()).hexdigest() for gap in decision.missing_aspects
                ),
                rewrite_chars=len(query) if query else None,
            )
        if not query or run.searches >= run.limits.searches:
            break
        if _normalize(query) == _normalize(request.question):
            stop = AgentReason.REPEATED_QUERY
            break
        try:
            QUERY.validate_python(query)
        except ValueError:
            break
        if (
            run.tool_count >= run.limits.tools
            or run.text_chars >= run.limits.text_chars
        ):
            break
        second = await run.search(query)
        retrievals.append(second)
        seen = {item.evidence_id for item in evidence}
        extra = tuple(item for item in second.context if item.evidence_id not in seen)
        if not extra:
            stop = AgentReason.NO_NEW_EVIDENCE
            break
        evidence += extra
    run.stop_reason = stop or AgentReason(decision.status.upper())
    supported = tuple(
        item for item in evidence if item.evidence_id in decision.evidence_ids
    )
    text = None
    citations = ()
    if decision.status == "conflicting":
        citations = tuple(
            Citation.model_validate(item, from_attributes=True) for item in supported
        )
    elif decision.status in ("complete", "partial"):
        result = await generate_answer(
            run.model("generate"),
            request.model_alias,
            request.question,
            supported,
            run.context,
            timeout_ms=run.limits.timeout_ms,
            max_tokens=4096,
        )
        if isinstance(result, ContractError):
            return result
        text = result.answer
        citations = result.citations
    run.citations = tuple(c.evidence_id for c in citations)
    decision = decision.model_copy(update={"degraded": run.decision.degraded})
    return AgentAnswer(
        run.context.trace_id, decision, text, citations, tuple(retrievals)
    )
