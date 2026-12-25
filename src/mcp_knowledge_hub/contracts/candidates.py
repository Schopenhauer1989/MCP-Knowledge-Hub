from typing import Annotated, Literal

from pydantic import Field, PositiveInt, StrictBool

from .base import Contract, FrozenMap
from .documents import Read
from .query import QueryText, SearchFilters

type Entry = Literal["manual", "playground"]
Revision = Annotated[PositiveInt, Field(strict=True)]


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


class ReviewScope(Contract):
    collection: str
    filters: SearchFilters
    versions: FrozenMap[str]


class Contribution(CandidateDraft):
    candidate_id: str


class ReviewCandidate(Contribution):
    contributions: tuple[Contribution, ...] = ()
    conflicts: tuple[Literal["filters", "answerable", "ranges"], ...] = ()
    inseparable: bool = False
    verified_scope: ReviewScope | None = None
    revision: Revision = 1
    status: Literal["pending", "needs_info", "rejected", "approved"]


class Decision(Contract):
    action: Literal["reject", "request_info"]
    revision: Revision


class Correction(Contract):
    action: Literal["edit"]
    revision: Revision
    query: QueryText
    filters: SearchFilters
    ranges: tuple[Read, ...]
    answerable: StrictBool


class Approval(Contract):
    action: Literal["approve"]
    revision: Revision
    originals: tuple[str, ...] = ()
    no_answer: ReviewScope | None = None


class Merge(Contract):
    action: Literal["merge"]
    revision: Revision
    other_id: str
    other_revision: Revision


type Review = Decision | Correction | Approval | Merge


class CandidateDetail(Contract):
    candidate: ReviewCandidate
    similar: tuple[str, ...] = ()
    scope: ReviewScope | None = None
    originals: tuple[str, ...] = ()


class TuningExclusion(Contract):
    candidate_id: str
    reason: Literal[
        "collection_changed",
        "evidence_changed",
        "scope_changed",
        "source_deleted",
        "pending",
        "needs_info",
        "rejected",
    ]


class TuningSet(Contract):
    usable: tuple[ReviewCandidate, ...]
    excluded: tuple[TuningExclusion, ...]


class Withdrawal(Contract):
    contribution_id: str
    confirm: str | None = None


class WithdrawalImpact(Contract):
    candidate_id: str
    revision: Revision
    contribution_id: str
    effect: Literal["delete", "review"]
    reason: Literal["only_source", "inseparable", "independent_sources"]
    manage_exported_copies: Literal[True] = True
    confirmation: str
    confirmed: bool
