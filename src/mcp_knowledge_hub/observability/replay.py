from ..contracts import Trace, TraceEvent
from ..contracts.base import Contract, FrozenMap
from ..contracts.execution import EvidenceReference


class Position(Contract):
    status: str
    rank: int | None = None
    score: float | None = None
    top_k: int | None = None
    max_tokens: int | None = None
    reason: str | None = None
    reference: EvidenceReference | None = None


class CandidateReplay(Contract):
    trace_id: str
    status: str
    stages: FrozenMap[Position]
    first_drop: str | None


def _position(event: TraceEvent, chunk_id: str) -> Position:
    route = event.dense or event.bm25
    if route:
        hit = next((h for h in route.hits if h.chunk_id == chunk_id), None)
        return Position(
            status=event.kind,
            top_k=event.top_k,
            rank=hit.rank if hit else None,
            score=hit.score if hit else None,
            reference=(event.references or {}).get(chunk_id),
        )
    if event.context:
        group = next((h for h in event.context.hits if chunk_id in h.chunk_ids), None)
        visible = group and chunk_id not in group.omitted_chunk_ids
        return Position(
            status=event.kind,
            top_k=event.context.top_k,
            max_tokens=event.context.max_tokens,
            rank=group.rank if group and visible else None,
            reason=group.reason if group else None,
            reference=group.reference if group and visible else None,
        )
    scores = event.rerank.hits if event.rerank else event.fusion or ()
    ranked = next((h for h in scores if h.chunk_id == chunk_id), None)
    return Position(
        status=event.kind,
        top_k=event.rerank.top_k if event.rerank else event.top_k,
        rank=ranked.rank if ranked else None,
        score=ranked.score if ranked else None,
        reason=ranked.drop_reason if ranked else None,
    )


def replay(trace: Trace, chunk_id: str) -> CandidateReplay:
    stages = {}
    first_drop = None
    for event in trace.events:
        if (
            event.stage not in ("dense", "bm25", "fusion", "rerank", "context")
            or event.kind == "start"
        ):
            continue
        position = _position(event, chunk_id)
        stages[event.stage] = position
        if position.reason and (event.stage != "context" or position.rank is None):
            first_drop = first_drop or event.stage
    return CandidateReplay(
        trace_id=trace.trace_id,
        status=trace.status,
        stages=stages,
        first_drop=first_drop,
    )
