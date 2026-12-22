import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, Self

from pydantic import Field, model_validator

from mcp_knowledge_hub.application.catalog import READ_LIMIT, Catalog, Unavailable
from mcp_knowledge_hub.contracts.base import Contract
from mcp_knowledge_hub.contracts.documents import TextRange
from mcp_knowledge_hub.contracts.execution import ContractError, ExecutionContext
from mcp_knowledge_hub.contracts.query import QueryResult
from mcp_knowledge_hub.infrastructure.workspace import Workspace


class Search(Contract):
    collection_id: str = Field(pattern=r"\S")
    query: str = Field(max_length=8192, pattern=r"\S")


class GetChunk(Contract):
    collection_id: str = Field(pattern=r"\S")
    chunk_id: str = Field(pattern=r"\S")
    max_chars: int = Field(gt=0, le=READ_LIMIT)


class ReadDocument(TextRange):
    collection_id: str = Field(pattern=r"\S")
    document_version_id: str = Field(pattern=r"\S")

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if self.end - self.start > READ_LIMIT:
            raise ValueError("Document read exceeds limit")
        return self


class ListCollections(Contract):
    pass


SCHEMAS = {
    "search_knowledge": Search,
    "get_chunk": GetChunk,
    "read_document": ReadDocument,
    "list_collections": ListCollections,
}

type Arguments = Search | GetChunk | ReadDocument | ListCollections
type ToolResult = QueryResult | tuple[str, ...] | str


class BaseTool(Protocol):
    async def execute(
        self, args: Arguments, context: ExecutionContext
    ) -> ToolResult | ContractError: ...


@dataclass(frozen=True)
class LocalTools:
    workspace: Workspace
    allowed: list[str] | None
    search: Callable[[Search, ExecutionContext], QueryResult | ContractError]

    async def execute(
        self, args: Arguments, context: ExecutionContext
    ) -> ToolResult | ContractError:
        task = asyncio.create_task(asyncio.to_thread(self._read, args, context))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            context.cancellation.set()
            await asyncio.gather(task, return_exceptions=True)
            raise

    def _read(self, args: Arguments, context: ExecutionContext):
        catalog = Catalog(self.workspace.manifest, self.allowed, context.cancellation)
        if isinstance(args, Search):
            catalog.authorize(args.collection_id)
            return self.search(args, context)
        with self.workspace.lease():
            if isinstance(args, ListCollections):
                return tuple(catalog.collections())
            if isinstance(args, GetChunk):
                _, items = catalog.window(args.collection_id, args.chunk_id, 0)
                return items[0].text[: args.max_chars]
            for member in catalog.members(args.collection_id):
                if member.chunk_set.document_version_id == args.document_version_id:
                    text = catalog.version(member).normalized_text
                    args.check_bounds(text)
                    return text[args.start : args.end]
            raise Unavailable
