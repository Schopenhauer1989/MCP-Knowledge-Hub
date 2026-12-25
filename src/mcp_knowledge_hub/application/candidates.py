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
from ..infrastructure.workspace import Workspace
from .feedback import FeedbackConflict, FeedbackMissing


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
            source = FeedbackSource(
                feedback_id=record.feedback_id,
                trace_id=record.trace_id,
                snapshot_id=record.snapshot_id,
                evidence_id=record.evidence_id,
                entry=consent.entry,
            )
            draft = CandidateDraft(
                collection=record.collection,
                query=consent.query,
                filters=consent.filters,
                ranges=record.ranges,
                answerable=bool(record.ranges) if record.kind != "irrelevant" else None,
                sources=(source,),
            )
            token = sha256(
                draft.model_dump_json(exclude_none=True).encode()
            ).hexdigest()
            if consent.confirm is None:
                return CandidatePreview(draft=draft, confirmation=token)
            if consent.confirm != token:
                raise FeedbackConflict("PREVIEW_CHANGED")
            existing = store.linked_candidate(feedback_id)
            if existing is None:
                incomplete = (
                    draft.query is None
                    or draft.filters is None
                    or draft.answerable is None
                )
                candidate = ReviewCandidate(
                    status="needs_info" if incomplete else "pending",
                    candidate_id=uuid4().hex,
                    **draft.model_dump(exclude_none=True),
                )
                store.add_candidate(candidate)
            elif (
                existing.model_dump(exclude={"candidate_id", "status"})
                == draft.model_dump()
            ):
                candidate = existing
            else:
                raise FeedbackConflict("FEEDBACK_ALREADY_LINKED")
            if not self.authorized(record.collection):
                raise PermissionError
            return candidate
