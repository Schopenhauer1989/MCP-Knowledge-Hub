from typing import Annotated, Self

from pydantic import (
    Field,
    NonNegativeInt,
    PositiveInt,
    field_validator,
    model_validator,
)

from .base import Contract, FrozenJson, FrozenMap
from .documents import Document, DocumentVersion, Excerpt

QueryText = Annotated[str, Field(max_length=8192, pattern=r"\S")]


class SearchFilters(Contract):
    source_key: str | None = None
    source_id: str | None = None
    document_id: str | None = None
    document_version_id: str | None = None
    chunk_id: str | None = None

    def matches_document(self, document: Document):
        return (
            self.source_key in (None, document.source_key)
            and self.source_id in (None, document.source_id)
            and self.document_id in (None, document.id)
        )

    @field_validator("*", mode="before")
    @classmethod
    def require_value(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Expected a non-empty filter value")
        return value


class Query(Contract):
    text: str
    collection_id: str
    snapshot_id: str


Extensions = FrozenMap[FrozenMap[FrozenJson]]


class Candidate(Contract):
    chunk_id: str
    route_ranks: FrozenMap[PositiveInt]
    scores: FrozenMap[float]
    stage_rank: PositiveInt
    extensions: Extensions = Field(default_factory=dict, validate_default=True)

    @field_validator("extensions")
    @classmethod
    def check_extensions(cls, extensions: Extensions) -> Extensions:
        reserved = cls.model_fields.keys()
        for plugin_id, fields in extensions.items():
            if (
                not plugin_id.strip()
                or plugin_id in reserved
                or reserved & fields.keys()
            ):
                raise ValueError("invalid plugin ID or reserved candidate field")
        return extensions


class ContextItem(Excerpt):
    evidence_id: str
    collection_id: str
    title: str
    chunk_ids: tuple[str, ...] = Field(min_length=1)
    text: str
    truncated: bool

    def verify_source(self, version: DocumentVersion) -> tuple[str, ...]:
        return self._verify(version, self.text)


class ContextResult(Contract):
    trace_id: str
    snapshot_id: str
    items: tuple[ContextItem, ...]
    tokens_used: NonNegativeInt


class RetrievalResult(Contract):
    trace_id: str
    snapshot_id: str
    status: str = Field(pattern=r"\S")
    candidates: tuple[Candidate, ...]
    warnings: tuple[str, ...] = ()
    failed_routes: FrozenMap[str] = Field(default_factory=dict, validate_default=True)
    evaluation_eligible: bool = True


class QueryResult(RetrievalResult):
    context: tuple[ContextItem, ...]
    tokens_used: NonNegativeInt = 0

    @property
    def retrieval(self) -> RetrievalResult:
        return RetrievalResult(
            **{key: getattr(self, key) for key in RetrievalResult.model_fields}
        )

    @property
    def context_result(self) -> ContextResult:
        return ContextResult(
            trace_id=self.trace_id,
            snapshot_id=self.snapshot_id,
            items=self.context,
            tokens_used=self.tokens_used,
        )

    @model_validator(mode="after")
    def check_evidence_versions(self) -> Self:
        versions: dict[str, tuple[str, str]] = {}
        for item in self.context:
            source = (item.collection_id, item.document_version_id)
            if versions.setdefault(item.evidence_id, source) != source:
                raise ValueError("evidence_id refers to multiple sources")
        return self
