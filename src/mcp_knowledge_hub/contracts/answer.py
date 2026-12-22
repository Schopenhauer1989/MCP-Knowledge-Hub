from typing import Literal, Self

from pydantic import Field, model_validator

from .base import Contract
from .execution import EvidenceReference
from .generation import Usage
from .query import ContextItem

type AnswerPolicy = Literal["partial", "strict"]


class Citation(EvidenceReference):
    collection_id: str
    title: str


class CitedAnswer(Contract):
    answer: str = Field(pattern=r"\S")
    citations: tuple[Citation, ...] = Field(min_length=1)


class AnswerResult(CitedAnswer):
    trace_id: str
    status: Literal["complete"]
    evidence: tuple[ContextItem, ...]
    usage: Usage | None

    @model_validator(mode="after")
    def validate_citations(self) -> Self:
        visible = {
            item.evidence_id: Citation.model_validate(item, from_attributes=True)
            for item in self.evidence
        }
        if any(visible.get(cite.evidence_id) != cite for cite in self.citations):
            raise ValueError("Citation outside visible evidence")
        return self


class InsufficientEvidence(Contract):
    trace_id: str
    status: Literal["insufficient"] = "insufficient"
    answer: None = None
    citations: tuple[()] = ()
    evidence: tuple[()] = ()
    usage: None = None
