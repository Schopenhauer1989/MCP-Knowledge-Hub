from typing import Protocol

from pydantic import Field

from ..application.catalog import READ_LIMIT
from ..contracts.base import Contract
from ..contracts.documents import TextRange
from ..contracts.execution import ContractError, ExecutionContext
from ..contracts.query import QueryResult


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
