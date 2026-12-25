from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from threading import Event
from uuid import uuid4

from ..contracts.candidates import (
    Approval,
    CandidateDetail,
    CandidateDraft,
    CandidatePreview,
    Correction,
    EvaluationConsent,
    FeedbackSource,
    Merge,
    Review,
    ReviewCandidate,
    ReviewScope,
)
from ..contracts.feedback import Feedback
from ..infrastructure.workspace import Workspace
from .catalog import Catalog, Unavailable
from .feedback import FeedbackConflict, FeedbackMissing
from .retrieval import searchable_chunks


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


def incomplete(draft: CandidateDraft):
    return (
        draft.query is None
        or draft.filters is None
        or draft.answerable is None
        or draft.answerable != bool(draft.ranges)
    )


def make_candidate(draft: CandidateDraft):
    return ReviewCandidate(
        status="needs_info" if incomplete(draft) else "pending",
        candidate_id=uuid4().hex,
        **draft.model_dump(exclude_none=True),
    )


def similar_queries(first: str | None, second: str | None):
    if not first or not second:
        return False

    def pairs(value: str):
        text = "".join(char for char in value.casefold() if char.isalnum())
        return set(zip(text, text[1:], strict=False))

    a, b = pairs(first), pairs(second)
    return first == second or bool(a) and 2 * len(a & b) >= 0.75 * (len(a) + len(b))


def contributions(item: ReviewCandidate):
    return item.contributions or (item,)


def merge_candidates(item: ReviewCandidate, other: ReviewCandidate):
    conflicts = tuple(
        field
        for field in ("filters", "answerable", "ranges")
        if field in item.conflicts
        or field in other.conflicts
        or getattr(item, field) != getattr(other, field)
    )
    return item.model_copy(
        update={
            "status": "needs_info" if conflicts or incomplete(item) else "pending",
            "verified_scope": None,
            "conflicts": conflicts,
            "inseparable": item.inseparable or other.inseparable,
            "sources": item.sources + other.sources,
            "contributions": contributions(item) + contributions(other),
        }
    )


def correct_candidate(item: ReviewCandidate, request: Correction):
    if request.answerable != bool(request.ranges):
        raise FeedbackConflict("EVIDENCE_CONFLICT")
    values = {
        "query": request.query,
        "filters": request.filters,
        "ranges": request.ranges,
        "answerable": request.answerable,
    }
    changed = any(getattr(item, key) != value for key, value in values.items())
    return item.model_copy(
        update={
            **values,
            "status": "pending",
            "verified_scope": None,
            "conflicts": (),
            "inseparable": item.inseparable or bool(item.contributions and changed),
        }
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

    def _detail(self, item: ReviewCandidate):
        unavailable = CandidateDetail(candidate=item)
        if incomplete(item) or item.filters is None:
            return unavailable
        manifest = self.workspace.manifest
        snapshot = manifest.active_snapshot(item.collection)
        if snapshot is None:
            return unavailable
        chunks = searchable_chunks(snapshot, item.collection, item.filters)
        members = {m.document.id: m for m, _ in chunks.values()}
        versions = {
            key: member.chunk_set.document_version_id for key, member in members.items()
        }
        originals = []
        if item.answerable:
            catalog = Catalog(manifest, [item.collection], Event())
            try:
                for span in item.ranges:
                    if versions.get(span.document_id) != span.document_version_id:
                        return unavailable
                    cursor = span.start
                    for start, end in sorted(
                        (part.start, part.end)
                        for _, chunk in chunks.values()
                        if chunk.document_version_id == span.document_version_id
                        for part in chunk.source_ranges
                    ):
                        if start <= cursor < end:
                            cursor = end
                    if cursor < span.end:
                        return unavailable
                    version = catalog.version(members[span.document_id])
                    originals.append(span.read(version.normalized_text))
            except (Unavailable, ValueError):
                return unavailable
            versions = {
                span.document_id: span.document_version_id for span in item.ranges
            }
        if not versions or manifest.any_revoked(set(versions.values())):
            return unavailable
        scope = ReviewScope(
            collection=item.collection, filters=item.filters, versions=versions
        )
        return CandidateDetail(candidate=item, scope=scope, originals=tuple(originals))

    @contextmanager
    def _access(self, candidate_id: str):
        with self.workspace.feedback() as store:
            item = store.candidate(candidate_id)
            if item is None:
                raise FeedbackMissing
            if not self.authorized(item.collection):
                raise PermissionError
            yield store, item
            if not self.authorized(item.collection):
                raise PermissionError

    def show(self, candidate_id: str):
        with self._access(candidate_id) as (store, item):
            similar = tuple(
                other.candidate_id
                for other in store.candidates()
                if other.candidate_id != item.candidate_id
                and other.collection == item.collection
                and similar_queries(item.query, other.query)
            )
            return self._detail(item).model_copy(update={"similar": similar})

    def _approve(self, item: ReviewCandidate, request: Approval):
        detail = self._detail(item)
        if (
            item.status != "pending"
            or item.conflicts
            or detail.scope is None
            or request.originals != detail.originals
            or request.no_answer != (None if item.answerable else detail.scope)
        ):
            raise FeedbackConflict("UNVERIFIED")
        return item.model_copy(
            update={"status": "approved", "verified_scope": detail.scope}
        )

    def review(self, candidate_id: str, request: Review):
        with self._access(candidate_id) as (store, item):
            if item.revision != request.revision:
                raise FeedbackConflict("REVISION_CHANGED")
            if isinstance(request, Merge):
                other = store.candidate(request.other_id)
                if other is None or other.collection != item.collection:
                    raise FeedbackMissing
                if (
                    other.revision != request.other_revision
                    or other.candidate_id == item.candidate_id
                ):
                    raise FeedbackConflict("MERGE_CONFLICT")
                result = merge_candidates(item, other)
                store.delete_candidate(other.candidate_id)
            elif isinstance(request, Correction):
                result = correct_candidate(item, request)
            elif isinstance(request, Approval):
                result = self._approve(item, request)
            else:
                status = "rejected" if request.action == "reject" else "needs_info"
                result = item.model_copy(
                    update={"status": status, "verified_scope": None}
                )
            result = result.model_copy(update={"revision": item.revision + 1})
            store.update_candidate(result)
            return result
