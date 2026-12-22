import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType
from typing import ClassVar, Protocol, Self

from pydantic import Field, model_validator

from mcp_knowledge_hub.application.catalog import READ_LIMIT, Catalog, Unavailable
from mcp_knowledge_hub.contracts.base import Contract
from mcp_knowledge_hub.contracts.documents import TextRange
from mcp_knowledge_hub.contracts.execution import ContractError, ExecutionContext
from mcp_knowledge_hub.contracts.query import QueryResult, QueryText
from mcp_knowledge_hub.infrastructure.workspace import Workspace


class _Command(Contract):
    result_type: ClassVar[type]
    search_cost: ClassVar[int] = 0

    def text_limit(self, remaining: int) -> int:
        return remaining


class _Scoped(_Command):
    collection_id: str = Field(pattern=r"\S")
    result_type = str

    def permitted(self, collection: str, chunks: set[str], versions: set[str]) -> bool:
        return self.collection_id == collection


class Search(_Scoped):
    query: QueryText
    result_type = QueryResult
    search_cost = 1

    def invoke(self, tools: "LocalTools", catalog: Catalog, context: ExecutionContext):
        catalog.authorize(self.collection_id)
        return tools.search(self, context)


class GetChunk(_Scoped):
    chunk_id: str = Field(pattern=r"\S")
    max_chars: int = Field(gt=0, le=READ_LIMIT)

    def permitted(self, collection: str, chunks: set[str], versions: set[str]) -> bool:
        return (
            super().permitted(collection, chunks, versions) and self.chunk_id in chunks
        )

    def text_limit(self, remaining: int) -> int:
        return self.max_chars

    def invoke(self, tools: "LocalTools", catalog: Catalog, context: ExecutionContext):
        _, items = catalog.window(self.collection_id, self.chunk_id, 0)
        return items[0].text[: self.max_chars]


class ReadDocument(TextRange, _Scoped):
    document_version_id: str = Field(pattern=r"\S")

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if self.end - self.start > READ_LIMIT:
            raise ValueError("Document read exceeds limit")
        return self

    def permitted(self, collection: str, chunks: set[str], versions: set[str]) -> bool:
        return (
            super().permitted(collection, chunks, versions)
            and self.document_version_id in versions
        )

    def text_limit(self, remaining: int) -> int:
        return self.end - self.start

    def invoke(self, tools: "LocalTools", catalog: Catalog, context: ExecutionContext):
        for member in catalog.members(self.collection_id):
            if member.chunk_set.document_version_id == self.document_version_id:
                return self.read(catalog.version(member).normalized_text)
        raise Unavailable


class ListCollections(_Command):
    result_type = tuple

    def permitted(self, collection: str, chunks: set[str], versions: set[str]) -> bool:
        return True

    def invoke(self, tools: "LocalTools", catalog: Catalog, context: ExecutionContext):
        return tuple(catalog.collections())


SCHEMAS = MappingProxyType(
    {
        "search_knowledge": Search,
        "get_chunk": GetChunk,
        "read_document": ReadDocument,
        "list_collections": ListCollections,
    }
)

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
        with self.workspace.lease():
            return args.invoke(self, catalog, context)
