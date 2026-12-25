from ..contracts.candidates import CandidateDraft, Contribution, ReviewCandidate


def incomplete(draft: CandidateDraft):
    return (
        draft.query is None
        or draft.filters is None
        or draft.answerable is None
        or draft.answerable != bool(draft.ranges)
    )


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


def rebuild(item: ReviewCandidate, remaining: list[Contribution]):
    if item.inseparable or not remaining:
        return None

    def pending(part: Contribution):
        return ReviewCandidate(
            status="needs_info" if incomplete(part) else "pending",
            **part.model_dump(
                include=set(Contribution.model_fields), exclude_none=True
            ),
        )

    result = pending(remaining[0])
    for part in remaining[1:]:
        result = merge_candidates(result, pending(part))
    return result.model_copy(
        update={"candidate_id": item.candidate_id, "revision": item.revision + 1}
    )
