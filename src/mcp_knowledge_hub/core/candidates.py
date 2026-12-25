from collections.abc import Callable

from ..contracts.candidates import (
    CandidateDraft,
    Contribution,
    JointEdit,
    ReviewCandidate,
)
from ..contracts.storage import SnapshotMember


def incomplete(draft: CandidateDraft):
    return (
        draft.query is None
        or draft.filters is None
        or draft.answerable is None
        or draft.answerable != bool(draft.ranges)
    )


def contributions(item: ReviewCandidate):
    return item.contributions or (item,)


def joint_edits(item: ReviewCandidate):
    if not item.inseparable:
        return item.joint_edits
    return (
        JointEdit(
            member_ids=tuple(part.candidate_id for part in item.contributions),
            **item.model_dump(
                include=set(CandidateDraft.model_fields), exclude_none=True
            ),
        ),
    )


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
            "inseparable": False,
            "joint_edits": joint_edits(item) + joint_edits(other),
            "sources": item.sources + other.sources,
            "contributions": contributions(item) + contributions(other),
        }
    )


def targets_document(part: CandidateDraft, member: SnapshotMember) -> bool:
    filters = part.filters
    if part.collection != member.document.collection_id or not filters:
        return False
    if not filters.matches_document(member.document):
        return False
    if filters.source_key is not None or filters.document_id is not None:
        return True
    if filters.document_version_id == member.chunk_set.document_version_id:
        return True
    return filters.chunk_id is not None and any(
        chunk.id == filters.chunk_id for chunk in member.chunk_set.chunks
    )


def withdraw_contributions(
    item: ReviewCandidate, affected: Callable[[Contribution | JointEdit], bool]
) -> tuple[tuple[str, ...], ReviewCandidate | None]:
    parts = contributions(item)
    removed = {part.candidate_id for part in parts if affected(part)}
    groups = {}
    for edit in joint_edits(item):
        if affected(edit) or not removed.isdisjoint(edit.member_ids):
            removed.update(edit.member_ids)
        else:
            groups.update(dict.fromkeys(edit.member_ids, edit))
    if not removed:
        return (), item
    removed_ids = tuple(p.candidate_id for p in parts if p.candidate_id in removed)
    by_id = {p.candidate_id: p for p in parts if p.candidate_id not in removed}
    pending = []
    for part in by_id.values():
        edit = groups.get(part.candidate_id)
        if edit and part.candidate_id != edit.member_ids[0]:
            continue
        draft = edit or part
        pending.append(
            ReviewCandidate(
                candidate_id=part.candidate_id,
                contributions=tuple(by_id[key] for key in edit.member_ids)
                if edit
                else (),
                inseparable=bool(edit),
                status="needs_info" if incomplete(draft) else "pending",
                **draft.model_dump(
                    include=set(CandidateDraft.model_fields), exclude_none=True
                ),
            )
        )

    if not pending:
        return removed_ids, None
    result = pending[0]
    for part in pending[1:]:
        result = merge_candidates(result, part)
    return removed_ids, result.model_copy(
        update={
            "candidate_id": item.candidate_id,
            "revision": item.revision + 1,
            "consent_revision": item.revision + 1,
        }
    )
