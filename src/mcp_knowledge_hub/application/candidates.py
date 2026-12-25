from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

from ..contracts.candidates import (
    CandidateDraft,
    CandidatePreview,
    EvaluationConsent,
    FeedbackSource,
    ReviewCandidate,
)
from ..contracts.feedback import Feedback
from ..infrastructure.workspace import Workspace
from .feedback import FeedbackConflict, FeedbackMissing


def draft_from_feedback(record: Feedback, consent: EvaluationConsent):
    source = FeedbackSource(
        feedback_id=record.feedback_id,
        trace_id=record.trace_id,
        snapshot_id=record.snapshot_id,
        evidence_id=record.evidence_id,
        entry=consent.entry,
    )
    return CandidateDraft(
        collection=record.collection,
        query=consent.query,
        filters=consent.filters,
        ranges=record.ranges,
        answerable=record.kind != "no_answer" if record.kind != "irrelevant" else None,
        sources=(source,),
    )


def make_candidate(draft: CandidateDraft):
    incomplete = (
        draft.query is None or draft.filters is None or draft.answerable is None
    )
    return ReviewCandidate(
        status="needs_info" if incomplete else "pending",
        candidate_id=uuid4().hex,
        **draft.model_dump(exclude_none=True),
    )


@dataclass(frozen=True)
class Candidates:
    workspace: Workspace
    authorized: Callable[[str], bool]

    def records(self):
        with self.workspace.feedback() as store:
            records = store.candidates()
        allowed = {c for c in {r.collection for r in records} if self.authorized(c)}
        return [r for r in records if r.collection in allowed]

    def from_feedback(self, feedback_id: str, consent: EvaluationConsent):
        with self.workspace.feedback() as store:
            record = store.get(feedback_id)
            if record is None:
                raise FeedbackMissing
            if not self.authorized(record.collection):
                raise PermissionError
            draft = draft_from_feedback(record, consent)
            token = sha256(
                draft.model_dump_json(exclude_none=True).encode()
            ).hexdigest()
            if consent.confirm is None:
                return CandidatePreview(draft=draft, confirmation=token)
            if consent.confirm != token:
                raise FeedbackConflict("PREVIEW_CHANGED")
            candidate = store.linked_candidate(feedback_id)
            if candidate is None:
                candidate = make_candidate(draft)
                store.add_candidate(candidate)
            elif (
                candidate.model_dump(include=set(CandidateDraft.model_fields))
                != draft.model_dump()
            ):
                raise FeedbackConflict("FEEDBACK_ALREADY_LINKED")
            if not self.authorized(record.collection):
                raise PermissionError
            return candidate
