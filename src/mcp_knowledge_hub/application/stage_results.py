from collections.abc import Mapping

from ..contracts.dataset import ChunkTarget
from ..contracts.evaluation import RankedHit, StageResult
from ..contracts.execution import EvidenceReference, Trace, TraceEvent
from ..core.evidence import EvidenceId


def missing_record(event: TraceEvent, refs: Mapping[str, EvidenceReference]) -> bool:
    if event.kind == "start":
        return True
    if event.kind != "success":
        return False
    if event.route:
        return event.route.candidate_count != len(event.route.hits) or any(
            item.chunk_id not in (event.references or {}) for item in event.route.hits
        )
    if event.context:
        return any(item.retention == "missing_record" for item in event.context.hits)
    ranked = event.ranked_hits
    return ranked is None or any(item.chunk_id not in refs for item in ranked)


def _ranked(
    ref: EvidenceReference, visible: tuple[str, ...] | None = None
) -> RankedHit:
    key = EvidenceId.parse(ref.evidence_id)
    return RankedHit(
        document_version_id=ref.document_version_id,
        source_ranges=ref.source_ranges,
        chunks=tuple(
            ChunkTarget(chunk_set_id=key.set_id, chunk_id=chunk)
            for chunk in key.chunk_ids
            if visible is None or chunk in visible
        ),
    )


def retained_stages(
    trace: Trace, *, attempt: int | None = None
) -> dict[str, StageResult]:
    refs = {
        key: ref
        for event in trace.events
        for key, ref in (event.references or {}).items()
    }
    stages = {}
    for event in trace.events:
        if event.kind != "success" or (attempt and event.attempt != attempt):
            continue
        if missing_record(event, refs):
            continue
        if route := event.route:
            route_refs = event.references or {}
            hits = tuple(_ranked(route_refs[h.chunk_id]) for h in route.hits)
        elif (ranked := event.ranked_hits) is not None:
            hits = tuple(
                _ranked(refs[h.chunk_id]) for h in ranked if h.drop_reason is None
            )
        elif event.context:
            hits = tuple(
                _ranked(h.reference, h.visible_chunk_ids)
                for h in event.context.hits
                if h.retention == "retained" and h.reference
            )
        else:
            continue
        stages[event.stage] = StageResult(hits=hits)
    return stages
