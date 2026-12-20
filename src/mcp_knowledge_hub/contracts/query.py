from pydantic import Field, JsonValue, PositiveInt, model_validator
from typing_extensions import Self

from .base import Contract
from .documents import DocumentVersion, Excerpt


class Query(Contract):
    text: str
    collection_id: str
    snapshot_id: str


class Candidate(Contract):
    chunk_id: str
    route_ranks: dict[str, PositiveInt]
    scores: dict[str, float]
    stage_rank: PositiveInt
    extensions: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_extensions(self) -> Self:
        reserved = type(self).model_fields.keys()
        for plugin_id, fields in self.extensions.items():
            if (
                not plugin_id.strip()
                or plugin_id in reserved
                or reserved & fields.keys()
            ):
                raise ValueError("invalid plugin ID or reserved candidate field")
        return self


class ContextItem(Excerpt):
    evidence_id: str
    collection_id: str
    title: str
    chunk_ids: tuple[str, ...] = Field(min_length=1)
    text: str
    truncated: bool

    def verify_source(self, version: DocumentVersion) -> tuple[str, ...]:
        return self._verify(version, self.text)


class QueryResult(Contract):
    trace_id: str
    snapshot_id: str
    status: str
    candidates: tuple[Candidate, ...]
    context: tuple[ContextItem, ...]
    warnings: tuple[str, ...] = ()
