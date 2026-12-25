from dataclasses import dataclass
from typing import Annotated, Literal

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


class CandidateLabel(ChunkTarget):
    relevance: StrictBool | Annotated[StrictInt, Field(ge=0)]


class Annotation(Contract):
    answerable: StrictBool
    evidence: tuple[Evidence, ...] = Field(
        default=(), validation_alias=AliasChoices("evidence", "required_evidence")
    )
    relevant_documents: tuple[NonBlank, ...] = ()
    relevant_chunks: tuple[ChunkTarget, ...] = ()
    candidate_labels: tuple[CandidateLabel, ...] = ()
    tags: tuple[str, ...] = ()
    reference_answer: str | None = None
    manual_filters: FrozenMap[FrozenJson] = Field(
        default_factory=dict, validate_default=True
    )


@dataclass(frozen=True)
class DatasetIssue:
    line: int | None
    case_id: str | None
    reason: str
    status: Literal["invalid", "stale", "pending"] = "invalid"


def issue_statuses(issues: tuple[DatasetIssue, ...]) -> dict[int | str, str]:
    statuses: dict[int | str, str] = {}
    for issue in issues:
        key = issue.line if issue.line is not None else issue.case_id
        if key is None or statuses.setdefault(key, issue.status) != issue.status:
            raise ValueError("inconsistent row status")
    return statuses
