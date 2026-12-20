from collections.abc import Mapping
from types import MappingProxyType

from pydantic import (
    Field,
    JsonValue,
    PositiveInt,
    field_serializer,
    field_validator,
    model_validator,
)
from typing_extensions import Self

from .base import Contract
from .documents import DocumentVersion, Excerpt


class Query(Contract):
    text: str
    collection_id: str
    snapshot_id: str


Extensions = Mapping[str, Mapping[str, JsonValue]]


class Candidate(Contract):
    chunk_id: str
    route_ranks: dict[str, PositiveInt]
    scores: dict[str, float]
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
        return MappingProxyType(
            {name: MappingProxyType(fields) for name, fields in extensions.items()}
        )

    @field_serializer("extensions")
    def serialize_extensions(
        self, extensions: Extensions
    ) -> dict[str, dict[str, JsonValue]]:
        return {name: dict(fields) for name, fields in extensions.items()}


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
    status: str = Field(pattern=r"\S")
    candidates: tuple[Candidate, ...]
    context: tuple[ContextItem, ...]
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def check_evidence_versions(self) -> Self:
        versions: dict[str, tuple[str, str]] = {}
        for item in self.context:
            source = (item.collection_id, item.document_version_id)
            if versions.setdefault(item.evidence_id, source) != source:
                raise ValueError("evidence_id refers to multiple sources")
        return self
