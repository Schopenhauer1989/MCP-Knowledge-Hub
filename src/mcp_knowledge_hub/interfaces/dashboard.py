from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Annotated, Any

from fastapi import HTTPException, Query
from pydantic import BaseModel, PositiveInt

from ..bootstrap.schema import EmbeddingComponent, LLMComponent
from ..contracts.answer import Citation
from ..contracts.execution import ContractError, Trace, TraceEvent
from ..contracts.query import QueryResult, SearchFilters
from ..observability import TraceHistory
from ..observability.events import read_trace
from ..observability.redaction import identifier, safe_version
from ..observability.replay import CandidateReplay, replay
from .jobs import Jobs, Management
from .mcp import Ask, Input, QueryText, delivery_error, execute


class Component(BaseModel):
    name: str
    category: str
    version: str | None
    capabilities: list[str]
    status: str
    parameters: dict[str, Any]
    metrics: dict[str, Any]
    display_schema: dict[str, Any]
    trace_id: str | None


class TraceSummary(BaseModel):
    trace_id: str
    stage: str
    timestamp: datetime
    duration_ms: float | None
    status: str
    error_code: str | None


class Overview(BaseModel):
    count: int
    incomplete: int
    success_rate: float | None
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    failures: list[TraceSummary]


class CandidateReplayRow(BaseModel):
    chunk_id: str
    replay: CandidateReplay


class TraceDetail(BaseModel):
    trace_id: str
    events: tuple[TraceEvent, ...]
    candidates: list[CandidateReplayRow]


class SearchRequest(Input):
    query: QueryText
    collection: str
    filters: SearchFilters | None = None
    top_k: PositiveInt | None = None
    rerank: bool = True


class SourceCitation(Citation):
    document_id: str


class Answer(BaseModel):
    trace_id: str
    status: str
    answer: str | None
    degraded: bool
    missing_aspects: list[str]
    citations: list[SourceCitation]


class RequestFailure(BaseModel):
    trace_id: str
    code: str
    retryable: bool


def detail(trace: Trace):
    groups: dict[str, list[TraceEvent]] = {}
    for event in trace.events:
        groups.setdefault(event.pipeline_trace_id or trace.trace_id, []).append(event)
    candidates = []
    for key, events in groups.items():
        ids = dict.fromkeys(
            chunk for event in events for chunk in (event.references or {})
        )
        part = Trace(trace_id=key, status=trace.status, events=tuple(events))
        candidates.extend(
            CandidateReplayRow(chunk_id=id, replay=replay(part, id)) for id in ids
        )
    return TraceDetail(
        trace_id=trace.trace_id, events=trace.events, candidates=candidates
    )


def components(jobs: Jobs):
    config = jobs.config
    for category, component in config.components.items():
        model = config.models[component.model_ref] if component.model_ref else None
        parameters: dict[str, Any] = {"provider": identifier(component.provider)}
        if isinstance(component, EmbeddingComponent) and component.dimension:
            parameters["dimension"] = component.dimension
        capabilities = []
        if isinstance(component, LLMComponent):
            capabilities = [
                key
                for key, supported in component.capabilities.model_dump().items()
                if supported
            ]
        yield Component(
            name=identifier(getattr(config.active, category)),
            category=category,
            version=safe_version(model.revision) if model else None,
            capabilities=capabilities,
            status="configured",
            parameters=parameters,
            display_schema={},
            metrics={},
            trace_id=None,
        )
    for plugin in jobs.registry.descriptions:
        history = TraceHistory(config.workspace).query(component=plugin.name, limit=1)
        event = next(
            (
                e
                for trace in history
                for e in reversed(trace.events)
                if e.stage == plugin.name and e.metrics
            ),
            None,
        )
        yield Component(
            name=identifier(plugin.name),
            category=identifier(plugin.category),
            version=safe_version(plugin.version),
            capabilities=list(map(identifier, plugin.capabilities)),
            status="enabled",
            parameters={
                "requires": list(map(identifier, plugin.requires)),
                "produces": list(map(identifier, plugin.produces)),
            },
            display_schema=event.model_dump(mode="json")["display_schema"]
            if event and event.display_schema
            else {},
            metrics=dict(event.metrics or {}) if event else {},
            trace_id=event.trace_id if event else None,
        )


Window = Annotated[int, Query(ge=1, le=10080)]


def routes(app: Management):
    @app.get("/api/v1/components")
    def discover() -> list[Component]:
        return list(components(app.jobs))

    @app.get("/api/v1/traces/{id}")
    def trace(id: str) -> TraceDetail:
        record = read_trace(app.jobs.config.workspace, id)
        if not record.events:
            raise HTTPException(404, "TRACE_NOT_FOUND")
        return detail(record)

    @app.get("/api/v1/traces")
    def traces(minutes: Window = 60) -> list[TraceSummary]:
        records = TraceHistory(app.jobs.config.workspace).query(
            since=datetime.now(UTC) - timedelta(minutes=minutes), limit=2**31
        )
        return [
            TraceSummary(
                trace_id=r.trace_id,
                stage=r.events[0].stage,
                timestamp=r.events[0].timestamp,
                duration_ms=None
                if r.status == "incomplete"
                else r.events[-1].duration_ms,
                status=r.status,
                error_code=r.events[-1].error.code
                if r.status != "incomplete" and r.events[-1].error
                else None,
            )
            for r in records
            if r.events
        ]

    @app.get("/api/v1/overview")
    def overview(minutes: Window = 60) -> Overview:
        records = [r for r in traces(minutes) if r.stage in ("root", "agent")]
        completed = [r for r in records if r.status != "incomplete"]
        durations = sorted(
            r.duration_ms for r in completed if r.duration_ms is not None
        )

        def percentile(n: int):
            return durations[ceil(len(durations) * n / 100) - 1] if durations else None

        return Overview(
            count=len(records),
            incomplete=len(records) - len(completed),
            success_rate=sum(r.status == "success" for r in completed) / len(completed)
            if completed
            else None,
            p50_ms=percentile(50),
            p95_ms=percentile(95),
            p99_ms=percentile(99),
            failures=[r for r in completed if r.status != "success"][:10],
        )

    @app.post("/api/v1/search")
    def search(request: SearchRequest) -> QueryResult | RequestFailure:
        catalog = app.jobs.catalog()
        catalog.authorize(request.collection)
        with app.jobs.workspace.lease():
            result = app.jobs.registry.search(
                app.jobs.workspace,
                request.query,
                request.collection,
                top_k=request.top_k,
                rerank=request.rerank,
                filters=request.filters.model_dump(exclude_none=True)
                if request.filters
                else None,
            )
            if isinstance(result, ContractError):
                return RequestFailure.model_validate(result.model_dump())
            error = delivery_error(
                app.jobs.config,
                catalog,
                app.jobs.authorized,
                request.collection,
                result.trace_id,
                {item.document_version_id for item in result.context},
            )
            if error:
                return RequestFailure.model_validate(error.model_dump())
            return result

    @app.post("/api/v1/ask")
    def ask(request: Ask) -> Answer | RequestFailure:
        if not app.jobs.config.features.agent:
            raise PermissionError

        with app.jobs.workspace.lease():
            data = execute(
                request,
                app.jobs.catalog(),
                app.jobs.registry,
                app.jobs.workspace,
                app.jobs.authorized,
                app.jobs.config,
            )
            return (
                RequestFailure.model_validate(data)
                if "code" in data
                else Answer.model_validate(data)
            )
