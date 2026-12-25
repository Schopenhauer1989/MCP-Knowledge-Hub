from typing import Literal

from pydantic import Field, StrictBool, StrictInt

from .base import Contract
from .documents import Read, TextRange
from .generation import Message
from .query import QueryText


class QuestionSelection(Contract):
    document_id: str
    document_version_id: str
    span: TextRange | None = None


class QuestionRequest(Contract):
    allow_remote: StrictBool = False
    confirm: str | None = None
    resume: str | None = None
    collection: str
    selections: tuple[QuestionSelection, ...] = Field(min_length=1)
    language: Literal["zh-CN", "en", "ja"]
    kind: Literal["keyword", "paraphrase", "distinguish", "multi_evidence"]
    count: StrictInt | None = Field(default=None, gt=0)


class Batch(Contract):
    count: int
    messages: tuple[Message, ...]


class QuestionPlan(Contract):
    material_bytes: int
    prompt_bytes: int
    context_tokens: int | None = None
    output_schema: str | None = None
    timeout_ms: int
    input_tokens: int
    output_tokens: int
    provider: str
    model: str
    revision: str
    deployment: str | None = None
    endpoint: str
    remote: bool
    calls: int
    batches: tuple[Batch, ...]
    ranges: tuple[Read, ...]


class QuestionPreview(QuestionPlan):
    job_id: str
    confirmation: str


class Rejection(Contract):
    batch: int
    item: int
    code: str


class QuestionReport(Contract):
    collection: str
    rejected: tuple[Rejection, ...] = ()
    job_id: str
    accepted: int = 0
    completed: int = 0
    resume: str | None = None


class Citation(Contract):
    source: str
    quote: str = Field(pattern=r"\S")


class Question(Contract):
    query: QueryText
    evidence: tuple[Citation, ...] = Field(min_length=1)


class Questions(Contract):
    questions: tuple[Question, ...]
