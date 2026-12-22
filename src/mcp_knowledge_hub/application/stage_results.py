from ..contracts.dataset import ChunkTarget
from ..contracts.evaluation import RankedHit, StageResult
from ..contracts.execution import EvidenceReference, Trace
from ..core.evidence import EvidenceId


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
        if route := event.route:
            route_refs = event.references or {}
            if any(h.chunk_id not in route_refs for h in route.hits):
                raise ValueError("missing route reference")
            hits = tuple(_ranked(route_refs[h.chunk_id]) for h in route.hits)
        elif (ranked := event.ranked_hits) is not None:
            if any(h.chunk_id not in refs for h in ranked if h.drop_reason is None):
                raise ValueError("missing candidate reference")
            hits = tuple(
                _ranked(refs[h.chunk_id]) for h in ranked if h.drop_reason is None
            )
        elif event.context:
            hits = tuple(
                _ranked(h.reference, h.visible_chunk_ids)
                for h in event.context.hits
                if h.reference
            )
        else:
            continue
        stages[event.stage] = StageResult(hits=hits)
    return stages
