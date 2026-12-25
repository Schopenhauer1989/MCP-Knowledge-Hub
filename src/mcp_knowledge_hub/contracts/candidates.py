from typing import Annotated, Literal

from pydantic import Field, PositiveInt

from .base import Contract
from .documents import Read
from .query import QueryText, SearchFilters

type Entry = Literal["manual", "playground"]


class EvaluationConsent(Contract):
    query: QueryText | None = None
    filters: SearchFilters | None = None
    entry: Entry = "manual"
    confirm: str | None = None


class FeedbackSource(Contract):
    kind: Literal["feedback"] = "feedback"
    feedback_id: str
    trace_id: str
    snapshot_id: str
    evidence_id: str | None = None
    entry: Entry


class ModelSource(Contract):
    kind: Literal["model"] = "model"
    job_id: str = Field(pattern=r"\S")
    batch: PositiveInt
    model_id: str = Field(pattern=r"\S")
    document_ids: tuple[str, ...] = ()


Source = Annotated[FeedbackSource | ModelSource, Field(discriminator="kind")]


class CandidateDraft(Contract):
    collection: str
    query: QueryText | None = None
    filters: SearchFilters | None = None
    ranges: tuple[Read, ...]
    answerable: bool | None = None
    sources: tuple[Source, ...] = Field(min_length=1)


class CandidatePreview(Contract):
    draft: CandidateDraft
    confirmation: str


class ReviewCandidate(CandidateDraft):
    candidate_id: str
    status: Literal["pending", "needs_info"]
