from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4

from ..contracts.candidates import ReviewCandidate
from ..contracts.documents import Read, TextRange
from ..contracts.execution import EvidenceReference
from ..contracts.feedback import (
    Correct,
    Feedback,
    FeedbackDraft,
    Irrelevant,
    Mark,
    Missing,
    NoAnswer,
)
from ..infrastructure.workspace import Workspace
from ..observability.events import read_trace
from .catalog import Catalog, SearchSnapshot, Unavailable
from .diagnosis import diagnose


class FeedbackConflict(Exception):
    pass


class FeedbackMissing(Exception):
    pass


def authorized_records[T: (Feedback, ReviewCandidate)](
    records: list[T], authorized: Callable[[str], bool]
):
    allowed = {c for c in {r.collection for r in records} if authorized(c)}
    return [r for r in records if r.collection in allowed]


@contextmanager
def access_feedback(
    workspace: Workspace, feedback_id: str, authorized: Callable[[str], bool]
):
    with workspace.feedback() as store:
        record = store.get(feedback_id)
        if record is None:
            raise FeedbackMissing
        if not authorized(record.collection):
            raise PermissionError
        yield store, record
        if not authorized(record.collection):
            raise PermissionError


def visible(snapshot: SearchSnapshot, evidence_id: str) -> EvidenceReference:
    for event in snapshot.trace.events:
        if not event.context:
            continue
        for hit in event.context.hits:
            ref = hit.reference
            if hit.rank and ref and ref.evidence_id == evidence_id:
                return ref
    raise Unavailable


def selected(ref: EvidenceReference, span: TextRange | None):
    if not span:
        return ref.source_ranges
    cursor = span.start
    for part in ref.source_ranges:
        if part.start <= cursor < part.end:
            cursor = part.end
        if cursor >= span.end:
            return (span,)
    raise ValueError


def targets(
    catalog: Catalog, snapshot: SearchSnapshot, mark: Mark
) -> tuple[tuple[Read, ...], str | None]:
    if isinstance(mark, NoAnswer):
        return (), None
    if isinstance(mark, Missing):
        catalog.selected_texts(snapshot, mark.ranges)
        return mark.ranges, None
    ref = visible(snapshot, mark.evidence_id)
    for member in snapshot.members:
        if member.chunk_set.document_version_id != ref.document_version_id:
            continue
        catalog.version(member)
        if isinstance(mark, Irrelevant):
            return (), member.document.id
        return tuple(
            Read(
                document_id=member.document.id,
                document_version_id=ref.document_version_id,
                start=span.start,
                end=span.end,
            )
            for span in selected(ref, mark.span)
        ), None
    raise Unavailable


def check_marks(draft: FeedbackDraft, records: list[Feedback]):
    for old in records:
        kinds = {old.kind, draft.kind}
        if "no_answer" in kinds and kinds & {"correct", "missing"}:
            raise FeedbackConflict("NO_ANSWER_CONFLICT")
        if old.evidence_id == draft.evidence_id:
            if old.kind != draft.kind:
                raise FeedbackConflict("RESULT_FEEDBACK_CONFLICT")
            if old.ranges == draft.ranges:
                return old


@dataclass(frozen=True)
class LocalFeedback:
    workspace: Workspace
    root: str
    catalog: Catalog
    authorized: Callable[[str], bool]

    def submit(self, trace_id: str, mark: Mark, *, dry_run: bool = False):
        trace = read_trace(self.root, trace_id)
        with self.workspace.feedback() as store:
            with self.catalog.search_snapshot(trace, self.authorized) as snapshot:
                ranges, irrelevant_document = targets(self.catalog, snapshot, mark)
                draft = FeedbackDraft(
                    trace_id=trace.trace_id,
                    collection=snapshot.collection,
                    snapshot_id=snapshot.generation,
                    kind=mark.kind,
                    evidence_id=mark.evidence_id
                    if isinstance(mark, (Correct, Irrelevant))
                    else None,
                    ranges=ranges,
                )
                existing = check_marks(draft, store.records(trace.trace_id))
                if dry_run:
                    return draft
                if existing:
                    return existing
                record = Feedback(feedback_id=uuid4().hex, **draft.model_dump())
                store.add(record, irrelevant_document)
        return record

    def records(self, trace_id: str | None = None):
        with self.workspace.feedback() as store:
            records = store.records(trace_id)
        return authorized_records(records, self.authorized)

    def delete(self, feedback_id: str):
        with access_feedback(self.workspace, feedback_id, self.authorized) as (
            store,
            record,
        ):
            self.catalog.authorize(record.collection)
            if store.linked_candidate(feedback_id):
                raise FeedbackConflict("FEEDBACK_ALREADY_LINKED")
            store.delete(feedback_id)
            return record

    def diagnose(self, feedback_id: str, threshold: float):
        with access_feedback(self.workspace, feedback_id, self.authorized) as (
            _,
            record,
        ):
            self.catalog.authorize(record.collection)
            trace = read_trace(self.root, record.trace_id)
            try:
                with self.catalog.search_snapshot(trace, self.authorized) as snapshot:
                    self.catalog.selected_texts(snapshot, record.ranges)
                readable = True
            except Unavailable:
                readable = False
            return diagnose(trace, record.ranges, threshold, readable)
