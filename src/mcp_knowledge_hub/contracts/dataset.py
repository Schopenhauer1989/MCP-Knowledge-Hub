from typing import Annotated

from pydantic import AliasChoices, ConfigDict, Field, StrictBool, StrictInt

from .base import Contract, FrozenJson, FrozenMap
from .documents import TextRange

NonBlank = Annotated[str, Field(pattern=r"\S")]


class Evidence(TextRange):
    model_config = ConfigDict(serialize_by_alias=True)

    document_version_id: NonBlank
    start: StrictInt = Field(alias="start_char")
    end: StrictInt = Field(alias="end_char")
    text: str | None = None


class ChunkTarget(Contract):
    chunk_set_id: NonBlank
    chunk_id: NonBlank


class Annotation(Contract):
    answerable: StrictBool
    evidence: tuple[Evidence, ...] = Field(
        default=(), validation_alias=AliasChoices("evidence", "required_evidence")
    )
    relevant_documents: tuple[NonBlank, ...] = ()
    relevant_chunks: tuple[ChunkTarget, ...] = ()
    tags: tuple[str, ...] = ()
    reference_answer: str | None = None
    manual_filters: FrozenMap[FrozenJson] = Field(
        default_factory=dict, validate_default=True
    )
