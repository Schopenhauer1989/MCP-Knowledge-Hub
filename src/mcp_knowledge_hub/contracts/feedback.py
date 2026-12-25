from typing import Literal

from pydantic import Field

from .base import Contract
from .documents import Read, TextRange
from .execution import ReferenceId


class Correct(Contract):
    kind: Literal["correct"]
    evidence_id: ReferenceId
    span: TextRange | None = None


class Irrelevant(Contract):
    kind: Literal["irrelevant"]
    evidence_id: ReferenceId


class Missing(Contract):
    kind: Literal["missing"]
    ranges: tuple[Read, ...] = Field(min_length=1)


class NoAnswer(Contract):
    kind: Literal["no_answer"]


type Mark = Correct | Irrelevant | Missing | NoAnswer


class FeedbackDraft(Contract):
    trace_id: str
    snapshot_id: str
    collection: str
    kind: Literal["correct", "irrelevant", "missing", "no_answer"]
    evidence_id: ReferenceId | None
    ranges: tuple[Read, ...]


class Feedback(FeedbackDraft):
    feedback_id: str
