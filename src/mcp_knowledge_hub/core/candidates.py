from ..contracts.candidates import (
    CandidateDraft,
    Contribution,
    JointEdit,
    ReviewCandidate,
)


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


def rebuild(item: ReviewCandidate, remaining: list[Contribution]):
    if item.inseparable or not remaining:
        return None

    by_id = {part.candidate_id: part for part in remaining}
    groups = {key: edit for edit in item.joint_edits for key in edit.member_ids}
    pending = []
    for part in remaining:
        edit = groups.get(part.candidate_id)
        if edit and (
            part.candidate_id != edit.member_ids[0]
            or not by_id.keys() >= set(edit.member_ids)
        ):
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
        return None
    result = pending[0]
    for part in pending[1:]:
        result = merge_candidates(result, part)
    return result.model_copy(
        update={
            "candidate_id": item.candidate_id,
            "revision": item.revision + 1,
            "consent_revision": item.revision + 1,
        }
    )
