from ..contracts.dataset import ChunkTarget
from ..contracts.evaluation import RankedHit, StageResult
from ..contracts.execution import EvidenceReference, Trace
from ..core.evidence import EvidenceId


def _ranked(ref: EvidenceReference, omitted: tuple[str, ...] = ()) -> RankedHit:
    key = EvidenceId.parse(ref.evidence_id)
    return RankedHit(
        document_version_id=ref.document_version_id,
        source_ranges=ref.source_ranges,
        chunks=tuple(
            ChunkTarget(chunk_set_id=key.set_id, chunk_id=chunk)
            for chunk in key.chunk_ids
            if chunk not in omitted
        ),
    )


def retained_stages(trace: Trace) -> dict[str, StageResult]:
    refs = {
        key: ref
        for event in trace.events
        for key, ref in (event.references or {}).items()
    }
    stages = {}
    for event in trace.events:
        if event.kind != "success":
            continue
        if route := event.dense or event.bm25:
            route_refs = event.references or {}
            if any(h.chunk_id not in route_refs for h in route.hits):
                raise ValueError("missing route reference")
            hits = tuple(_ranked(route_refs[h.chunk_id]) for h in route.hits)
        elif event.fusion is not None or event.rerank:
            ranked = event.rerank.hits if event.rerank else event.fusion or ()
            if any(h.chunk_id not in refs for h in ranked if h.drop_reason is None):
                raise ValueError("missing candidate reference")
            hits = tuple(
                _ranked(refs[h.chunk_id]) for h in ranked if h.drop_reason is None
            )
        elif event.context:
            hits = tuple(
                _ranked(h.reference, h.omitted_chunk_ids)
                for h in event.context.hits
                if h.reference
            )
        else:
            continue
        stages[event.stage] = StageResult(hits=hits)
    return stages
