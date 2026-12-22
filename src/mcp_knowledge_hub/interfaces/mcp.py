import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Annotated, Literal

import anyio
from mcp import types
from mcp.server import Server
from mcp.shared.message import SessionMessage
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from ..application.catalog import READ_LIMIT, Catalog, Unavailable, filename
from ..bootstrap import Registry
from ..bootstrap.schema import Config
from ..contracts import ContractError
from ..contracts.answer import AnswerPolicy
from ..contracts.documents import TextRange
from ..contracts.query import ContextItem, QueryText, SearchFilters
from ..contracts.storage import SnapshotMember
from ..core.evidence import clip_item
from ..infrastructure.workspace import Workspace
from ..observability.events import local_dispatcher
from ..observability.redaction import redact_credential_values, redact_credentials
from .stdio import effective_collections


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_min_length=1)


class Page(Input):
    cursor: Annotated[str, Field(pattern=r"^[0-9]{1,12}$")] | None = None
    limit: Annotated[int, Field(ge=1, le=100)] = 20


class Documents(Page):
    collection: str


class Metadata(Input):
    document_id: str
    document_version_id: str | None = None


class Ask(Input):
    policy: AnswerPolicy = "partial"
    question: QueryText
    collection: str
    filters: SearchFilters | None = None


class Search(Input):
    query: QueryText
    collection: str
    top_k: PositiveInt | None = None
    max_tokens: PositiveInt | None = None
    filters: SearchFilters | None = None
    mode: Literal["standard", "compact"] = "standard"


class GetChunk(Input):
    collection: str
    chunk_id: str


class Related(GetChunk):
    window: Annotated[int, Field(ge=0, le=5)] = 1


class Read(TextRange):
    document_id: str
    document_version_id: str


TOOLS = {
    "list_collections": (Page, "List accessible published collections."),
    "list_documents": (Documents, "List active documents in a collection."),
    "get_document_metadata": (Metadata, "Inspect an accessible document version."),
    "search_knowledge": (Search, "Search a collection for cited evidence."),
    "get_chunk": (GetChunk, "Read the original chunk by ID."),
    "get_related_chunks": (Related, "Read a same-version window around a chunk."),
    "read_document": (
        Read,
        "Read a version by zero-based character range [start, end).",
    ),
}


def summary(member: SnapshotMember):
    return {
        "document_id": member.document.id,
        "document_version_id": member.chunk_set.document_version_id,
        "collection": member.document.collection_id,
        "title": filename(member),
    }


def evidence(member: SnapshotMember, item: ContextItem):
    return {
        **summary(member),
        "chunk_id": item.chunk_ids[0],
        "chunk_ids": item.chunk_ids,
        "evidence_id": item.evidence_id,
        "text": item.text,
        "source_ranges": [[span.start, span.end] for span in item.source_ranges],
        "source": {"file": filename(member), "title": item.title},
        "truncated": item.truncated,
    }


def delivery_error(
    config: Config,
    catalog: Catalog,
    authorized: Callable[[str], bool],
    collection: str,
    trace_id: str,
    versions: set[str],
    *,
    stage: str = "access",
    missing: bool = False,
) -> ContractError | None:
    if not authorized(collection):
        code = "ACCESS_DENIED"
    elif missing or catalog.manifest.any_revoked(versions):
        code = "EVIDENCE_UNAVAILABLE"
    else:
        return None
    error = ContractError(
        stage=stage,
        trace_id=trace_id,
        code=code,
        retryable=False,
        safe_message="Result unavailable",
    )
    if config.features.observability:
        local_dispatcher(
            config.workspace, (), jsonl=config.observability.log_jsonl
        ).record_delivery_failure(error)
    return error


def execute(
    request: Input | Read,
    catalog: Catalog,
    registry: Registry,
    workspace: Workspace,
    authorized: Callable[[str], bool],
    config: Config,
):
    if isinstance(request, Ask):
        catalog.authorize(request.collection)
        result = registry.ask_agent(
            workspace,
            request.question,
            request.collection,
            policy=request.policy,
            cancellation=catalog.cancellation,
            authorized=authorized,
            filters=request.filters.model_dump(exclude_none=True)
            if request.filters
            else None,
        )
        if not isinstance(result, ContractError):
            try:
                citations = [
                    {
                        **cite.model_dump(mode="json"),
                        "document_id": catalog.source(cite.evidence_id).document.id,
                    }
                    for cite in result.citations
                ]
            except (KeyError, Unavailable, PermissionError):
                citations = None
            versions = {
                item.document_version_id
                for search in result.retrievals
                for item in search.context
            }
            error = delivery_error(
                config,
                catalog,
                authorized,
                request.collection,
                result.trace_id,
                versions,
                stage="agent",
                missing=citations is None,
            )
            if not error:
                return {
                    "trace_id": result.trace_id,
                    "answer": redact_credential_values(result.answer)
                    if result.answer
                    else None,
                    "status": result.decision.status,
                    "degraded": result.decision.degraded,
                    "missing_aspects": [
                        redact_credentials(gap)
                        for gap in result.decision.missing_aspects
                    ],
                    "citations": citations,
                }
            result = error
        return {
            "code": result.code,
            "status": "error",
            "trace_id": result.trace_id,
            "retryable": result.retryable,
        }
    if isinstance(request, Search):
        catalog.authorize(request.collection)
        result = registry.search(
            workspace,
            request.query,
            request.collection,
            filters=request.filters.model_dump(exclude_none=True)
            if request.filters
            else None,
            top_k=request.top_k,
            max_tokens=request.max_tokens,
            cancellation=catalog.cancellation,
        )
        if isinstance(result, ContractError):
            return {
                "code": result.code,
                "trace_id": result.trace_id,
                "retryable": result.retryable,
            }
        hits = []
        missing = False
        try:
            for rank, item in enumerate(result.context, 1):
                member = catalog.source(item.evidence_id)
                if request.mode == "compact" and len(item.text) > 160:
                    item = clip_item(item, 160)
                hits.append({"rank": rank, **evidence(member, item)})
        except (KeyError, Unavailable, PermissionError):
            missing = True
        error = delivery_error(
            config,
            catalog,
            authorized,
            request.collection,
            result.trace_id,
            {item.document_version_id for item in result.context},
            missing=missing,
        )
        if error:
            return {
                "code": error.code,
                "trace_id": error.trace_id,
                "retryable": error.retryable,
            }
        return {
            "trace_id": result.trace_id,
            "snapshot_id": result.snapshot_id,
            "status": result.status,
            "degraded": result.status == "degraded",
            "truncated": any(h["truncated"] for h in hits)
            or sum(len(item.chunk_ids) for item in result.context)
            < len(result.candidates),
            "results": hits,
        }
    if isinstance(request, GetChunk):
        radius = request.window if isinstance(request, Related) else 0
        member, items = catalog.window(request.collection, request.chunk_id, radius)
        results = [evidence(member, item) for item in items]
        catalog.verify_delivery([member], authorized)
        if isinstance(request, Related):
            return {"results": results, "truncated": any(i.truncated for i in items)}
        return results[0]
    if isinstance(request, Read):
        member, version, _ = catalog.document(
            request.document_id, request.document_version_id
        )
        text = version.normalized_text
        end = min(len(text), request.end, request.start + READ_LIMIT)
        if request.start >= end:
            return {"code": "INVALID_ARGUMENT"}
        catalog.verify_delivery([member], authorized)
        return {
            **summary(member),
            "text": text[request.start : end],
            "source": {"file": filename(member)},
            "source_ranges": [[request.start, end]],
            "truncated": end < request.end,
        }
    if isinstance(request, Page):
        start = int(request.cursor or 0)
        end = start + request.limit
        if isinstance(request, Documents):
            members = catalog.members(request.collection)
            total = len(members)
            page = {"documents": [summary(m) for m in members[start:end]]}
            catalog.verify_delivery(members[start:end], authorized)
        else:
            names = catalog.collections()
            total = len(names)
            page = {"collections": names[start:end]}
        return {**page, "cursor": str(end) if end < total else None}
    if isinstance(request, Metadata):
        member, version, _ = catalog.document(
            request.document_id, request.document_version_id
        )
        catalog.verify_delivery([member], authorized)
        return {
            **summary(member),
            "source": {"file": filename(member)},
            "status": "published",
            "pages_available": any(b.page for b in version.blocks),
        }
    raise ValueError


def response(data: dict):
    return types.CallToolResult(
        structuredContent=data,
        content=[
            types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))
        ],
        isError="code" in data,
    )


def create_server(
    profile: Path,
    config: Config,
    registry: Registry,
    workspace: Workspace,
    slots: anyio.CapacityLimiter,
):
    server = Server("knowledge-hub")
    tools = TOOLS.copy()
    if config.features.agent and config.mcp.expose_ask:
        tools["ask_knowledge"] = (Ask, "Answer a question with cited evidence.")

    @server.list_tools()
    async def list_tools():
        return [
            types.Tool(
                name=name,
                description=description,
                inputSchema=model.model_json_schema(),
                annotations=types.ToolAnnotations(readOnlyHint=True),
            )
            for name, (model, description) in tools.items()
        ]

    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict):
        if name not in tools:
            return response({"code": "UNKNOWN_TOOL"})
        try:
            request = tools[name][0].model_validate(arguments)
        except ValueError:
            return response({"code": "INVALID_ARGUMENT"})
        cancel = Event()

        def invoke():
            allowed = effective_collections(profile, config)

            def authorized(name: str):
                try:
                    latest = effective_collections(profile, config)
                except Exception:
                    return False
                return (allowed is None or name in allowed) and (
                    latest is None or name in latest
                )

            with workspace.lease():
                result = execute(
                    request,
                    Catalog(workspace.manifest, allowed, cancel),
                    registry,
                    workspace,
                    authorized,
                    config,
                )
                if not isinstance(request, Page) or isinstance(request, Documents):
                    return result
                latest = effective_collections(profile, config)
                if latest is not None and (
                    allowed is None or not set(allowed).issubset(latest)
                ):
                    raise PermissionError
                return result

        def finished(future: asyncio.Future):
            slots.release_on_behalf_of(cancel)
            if cancel.is_set():
                logging.getLogger("knowledge_hub.runtime").info("request_cancelled")
                if not future.cancelled():
                    future.exception()

        try:
            slots.acquire_on_behalf_of_nowait(cancel)
        except anyio.WouldBlock:
            return response({"code": "CORE_BUSY", "retryable": True})
        try:
            future = asyncio.get_running_loop().run_in_executor(None, invoke)
        except Exception:
            slots.release_on_behalf_of(cancel)
            return response({"code": "EXECUTION_FAILED"})
        future.add_done_callback(finished)
        try:
            return response(await asyncio.shield(future))
        except asyncio.CancelledError:
            cancel.set()
            raise
        except PermissionError:
            return response({"code": "ACCESS_DENIED"})
        except Unavailable:
            return response({"code": "EVIDENCE_UNAVAILABLE"})
        except Exception:
            return response({"code": "EXECUTION_FAILED"})

    return server


async def session(
    server: Server, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
):
    incoming, requests = anyio.create_memory_object_stream[SessionMessage | Exception]()
    responses, outgoing = anyio.create_memory_object_stream[SessionMessage]()

    async def receive():
        async with incoming:
            while line := await reader.readline():
                try:
                    message = types.JSONRPCMessage.model_validate_json(line)
                except ValueError:
                    await incoming.send(ValueError("Invalid JSON-RPC message"))
                else:
                    await incoming.send(SessionMessage(message))

    async def send():
        async with outgoing:
            async for response in outgoing:
                data = response.message.model_dump_json(
                    by_alias=True, exclude_none=True
                )
                writer.write(data.encode() + b"\n")
                await writer.drain()

    async with asyncio.TaskGroup() as group:
        group.create_task(receive())
        group.create_task(send())
        await server.run(requests, responses, server.create_initialization_options())
