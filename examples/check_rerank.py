import json
from pathlib import Path

from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import (
    Candidate,
    ContractError,
    ExecutionContext,
    TraceEvent,
)
from mcp_knowledge_hub.observability import EventDispatcher, Tracer

examples = Path(__file__).parent
config = resolve_config(
    examples / "config/local.yaml", modules=[examples / "rerank.yaml"], environ={}
)
texts = {
    "a" * 64: "A violin has four strings.",
    "b" * 64: "Paris is the capital of France.",
    "c" * 64: "Tokyo is the capital of Japan.",
}
candidates = tuple(
    Candidate(
        chunk_id=key, stage_rank=i, route_ranks={"dense": i}, scores={"dense": 1 / i}
    )
    for i, key in enumerate(texts, 1)
)
events: list[TraceEvent] = []
ctx = ExecutionContext(trace_id="smoke")
with Registry(config) as registry:
    result = Tracer(config_fingerprint=config.fingerprint).trace(
        ctx,
        EventDispatcher(events.append),
        lambda root: registry.reranker().rerank(
            "What is the capital of Japan?",
            candidates,
            texts=texts,
            context=ctx,
            parent=root,
        ),
    )
if isinstance(result, ContractError):
    raise SystemExit(result.model_dump_json())
end = next(e for e in events if e.stage == "rerank" and e.kind == "success")
ids = [c.chunk_id for c in result.candidates]
assert result.status == "success" and ids[0] == "c" * 64
assert sorted(ids) == sorted(texts)
assert end.rerank and [h.chunk_id for h in end.rerank.hits] == ids
print(
    json.dumps(
        {
            "model": config.summary["components"]["reranker"],
            "batch_size": config.retrieval.reranker.batch_size,
            "duration_ms": end.duration_ms,
            "output": ids,
        }
    )
)
