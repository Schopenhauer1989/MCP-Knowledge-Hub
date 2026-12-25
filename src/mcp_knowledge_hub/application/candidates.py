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
    ScopeChange,
    TuningExclusion,
    TuningSet,
    Withdrawal,
    WithdrawalImpact,
)
from ..contracts.documents import Read
from ..contracts.feedback import Feedback
from ..contracts.query import SearchFilters
from ..contracts.storage import JobError, Snapshot
from ..core.candidates import (
    contributions,
    incomplete,
    joint_edits,
    merge_candidates,
    rebuild,
)
from ..core.evaluation import evidence_coverage
from ..infrastructure.workspace import Workspace
from .catalog import Catalog, Unavailable
from .feedback import (
    FeedbackConflict,
    FeedbackMissing,
    access_feedback,
    authorized_records,
)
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
            "joint_edits": () if changed else item.joint_edits,
            "inseparable": item.inseparable or bool(item.contributions and changed),
        }
    )


def review_scope(
    snapshot: Snapshot, filters: SearchFilters, ranges: tuple[Read, ...]
) -> ReviewScope | None:
    collection = snapshot.build.collection_id
    chunks = searchable_chunks(snapshot, collection, filters)
    if not chunks:
        return None
    members = {m.document.id: m for m, _ in chunks.values()}
    versions = {
        key: member.chunk_set.document_version_id for key, member in members.items()
    }
    if ranges:
        for span in ranges:
            if versions.get(span.document_id) != span.document_version_id:
                return None
            allowed = [
                chunk
                for chunk in members[span.document_id].chunk_set.chunks
                if chunk.id in chunks
            ]
            if evidence_coverage(span, allowed) < 1:
                return None
        versions = {span.document_id: span.document_version_id for span in ranges}
    return ReviewScope(collection=collection, filters=filters, versions=versions)


def scope_change(
    approved: ReviewScope | None, current: ReviewScope | None, ranges: tuple[Read, ...]
) -> ScopeChange | None:
    if current and approved == current:
        return None
    return "evidence_changed" if ranges else "scope_changed"


def current_scope(item: ReviewCandidate, snapshot: Snapshot | None):
    if snapshot and item.filters is not None and not incomplete(item):
        return review_scope(snapshot, item.filters, item.ranges)


@dataclass(frozen=True)
class Candidates:
    workspace: Workspace
    authorized: Callable[[str], bool]

    def records(self):
        with self.workspace.feedback() as store:
            return authorized_records(store.candidates(), self.authorized)

    def from_feedback(self, feedback_id: str, consent: EvaluationConsent):
        with access_feedback(self.workspace, feedback_id, self.authorized) as (
            store,
            record,
        ):
            epoch = store.consent_epoch(feedback_id)
            if epoch is None:
                raise FeedbackConflict("SOURCE_DELETED")
            draft = draft_from_feedback(record, consent)
            token = sha256(
                (epoch + draft.model_dump_json(exclude_none=True)).encode()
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
            return candidate

    def tuning_set(self, collection: str, snapshot: Snapshot | None = None):
        with self.tuning_view(collection, snapshot) as (_, tuning, _):
            return tuning

    @contextmanager
    def tuning_view(self, collection: str, snapshot: Snapshot | None = None):
        with self.workspace.feedback() as store:
            if not self.authorized(collection):
                raise PermissionError
            snapshot = snapshot or self.workspace.manifest.active_snapshot(collection)
            usable, excluded = [], []
            for item in authorized_records(store.candidates(), self.authorized):
                if item.collection != collection:
                    reason = "collection_changed"
                elif item.status != "approved":
                    reason = item.status
                else:
                    reason = scope_change(
                        item.verified_scope, current_scope(item, snapshot), item.ranges
                    )
                    if reason is None:
                        usable.append(item)
                        continue
                excluded.append(
                    TuningExclusion(candidate_id=item.candidate_id, reason=reason)
                )
            excluded.extend(
                TuningExclusion(candidate_id=key, reason="source_deleted")
                for key in store.deleted_candidates(collection)
            )
            yield (
                store,
                TuningSet(usable=tuple(usable), excluded=tuple(excluded)),
                snapshot,
            )
            if not self.authorized(collection):
                raise PermissionError

    def _detail(self, item: ReviewCandidate):
        unavailable = CandidateDetail(candidate=item)
        manifest = self.workspace.manifest
        snapshot = manifest.active_snapshot(item.collection)
        if snapshot is None:
            return unavailable
        scope = current_scope(item, snapshot)
        if not scope or manifest.any_revoked(set(scope.versions.values())):
            return unavailable
        originals = []
        if item.answerable:
            members = {m.document.id: m for m in snapshot.members}
            catalog = Catalog(manifest, [item.collection], Event())
            try:
                texts = {
                    key: catalog.version(members[key]).normalized_text
                    for key in scope.versions
                }
                originals = [span.read(texts[span.document_id]) for span in item.ranges]
            except (Unavailable, ValueError):
                return unavailable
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

    def check_consent(self, candidate_id: str, revision: int):
        with self.workspace.feedback() as store:
            item = store.candidate(candidate_id)
            if item is None or item.consent_revision > revision:
                raise JobError
            if not self.authorized(item.collection):
                raise PermissionError

    def withdraw(self, candidate_id: str, request: Withdrawal):
        with self._access(candidate_id) as (store, item):
            parts = contributions(item)
            removed = next(
                (
                    edit.member_ids
                    for edit in joint_edits(item)
                    if request.contribution_id in edit.member_ids
                ),
                (request.contribution_id,),
            )
            remaining = [p for p in parts if p.candidate_id not in removed]
            if len(remaining) == len(parts):
                raise FeedbackConflict("SOURCE_CHANGED")
            replacement = rebuild(item, remaining)
            token = sha256(
                f"{candidate_id}:{item.revision}:{request.contribution_id}".encode()
            ).hexdigest()
            if request.confirm is not None:
                if token != request.confirm:
                    raise FeedbackConflict("PREVIEW_CHANGED")
                store.revoke(item, replacement)
            return WithdrawalImpact(
                candidate_id=candidate_id,
                revision=item.revision,
                contribution_id=request.contribution_id,
                removed_ids=removed,
                effect="review" if replacement else "delete",
                reason="independent_sources"
                if replacement
                else "inseparable"
                if len(parts) > 1
                else "only_source",
                confirmation=token,
                confirmed=request.confirm is not None,
            )

    def show(self, candidate_id: str):
        with self._access(candidate_id) as (store, item):
            similar = tuple(
                other.candidate_id
                for other in store.candidates()
                if other.candidate_id != item.candidate_id
                and other.collection == item.collection
                and similar_queries(item.query, other.query)
            )
            detail = self._detail(item)
            reason = (
                scope_change(item.verified_scope, detail.scope, item.ranges)
                if item.status == "approved"
                else None
            )
            return detail.model_copy(
                update={"similar": similar, "invalid_reason": reason}
            )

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
