import json
from hashlib import sha256
from typing import Any

import pytest
from pydantic import BaseModel

from mcp_knowledge_hub import contracts as c

INTERVAL = {"start": 0, "end": 1}
SPAN = {**INTERVAL, "block_id": "b"}
BLOCK = {"block_id": "b", "kind": "paragraph", "range": INTERVAL}
EXCERPT = {"document_version_id": "v", "source_ranges": [SPAN]}
CHUNK = {
    **EXCERPT,
    "id": "ch",
    "chunk_set_id": "set",
    "original_text": "🙂",
    "retrieval_text": "Guide 🙂",
    "metadata": {"tags": [{"lang": "ja"}]},
}
CANDIDATE = {
    "chunk_id": "ch",
    "route_ranks": {"dense": 1},
    "scores": {"dense": 0.75},
    "stage_rank": 1,
    "extensions": {"ranker": {"weights": [0.5, 1.0]}},
}
ITEM = {
    **EXCERPT,
    "evidence_id": "e",
    "collection_id": "demo",
    "title": "Guide",
    "chunk_ids": ["ch"],
    "text": "🙂",
    "truncated": False,
}
ERROR = {
    "trace_id": "t",
    "code": "TIMEOUT",
    "retryable": True,
    "stage": "dense",
    "safe_message": "超时",
}
EVENT = {
    "trace_id": "t",
    "event_id": "e1",
    "span_id": "s",
    "stage": "dense",
    "kind": "timeout",
    "seq": 1,
    "timestamp": "2026-01-02T00:00:00Z",
    "error": ERROR,
}
SPACE = {
    "model": "demo",
    "revision": "v1",
    "preprocessing": "raw",
    "dimension": 2,
    "normalization": "l2",
}
SAMPLES: dict[type[BaseModel], dict[str, Any]] = {
    c.EmbeddingSpace: SPACE,
    c.EmbeddingVector: {"space": SPACE, "values": [0.0, 1.0]},
    c.StageDescription: {
        "category": "transform",
        "name": "append",
        "version": "1.0",
        "params_schema": {"required": ["suffix"]},
        "display_schema": {"properties": {"text": {"type": "string"}}},
        "requires": ["text"],
        "produces": ["text"],
    },
    c.StageParams: {},
    c.StageData: {"fields": {"tags": [{"lang": "ja"}]}},
    c.TextRange: INTERVAL,
    c.SourceRange: SPAN,
    c.DocumentBlock: BLOCK,
    c.Document: {
        "id": "d",
        "collection_id": "demo",
        "source_id": "root",
        "source_key": "guide.md",
    },
    c.DocumentVersion: {
        "id": "v",
        "document_id": "d",
        "file_hash": "raw",
        "parser_fingerprint": "fixture",
        "normalized_text": "🙂",
        "normalized_text_hash": sha256("🙂".encode()).hexdigest(),
        "blocks": [BLOCK],
    },
    c.Chunk: CHUNK,
    c.ChunkSet: {
        "id": "set",
        "document_version_id": "v",
        "splitter_fingerprint": "fixture",
        "chunks": [CHUNK],
    },
    c.Candidate: CANDIDATE,
    c.ContextItem: ITEM,
    c.Query: {"text": "查找", "collection_id": "demo", "snapshot_id": "s1"},
    c.ContextResult: {
        "trace_id": "t",
        "snapshot_id": "s1",
        "items": [ITEM],
        "tokens_used": 1,
    },
    c.RetrievalResult: {
        "trace_id": "t",
        "snapshot_id": "s1",
        "status": "success",
        "candidates": [CANDIDATE],
    },
    c.QueryResult: {
        "trace_id": "t",
        "snapshot_id": "s1",
        "status": "success",
        "candidates": [CANDIDATE],
        "context": [ITEM],
    },
    c.ContractError: ERROR,
    c.TraceEvent: EVENT,
    c.Trace: {"trace_id": "t", "status": "failed", "events": [EVENT]},
    c.ExecutionContext: {"trace_id": "t", "run_id": "r", "snapshot_id": "s1"},
}


def test_every_exported_dto_has_a_sample():
    exported = (getattr(c, name) for name in c.__all__)
    assert set(SAMPLES) == {
        item
        for item in exported
        if isinstance(item, type) and issubclass(item, BaseModel)
    }


@pytest.mark.parametrize("model", SAMPLES)
def test_strict_json_roundtrip(model: type[BaseModel]):
    sample = SAMPLES[model]
    value = model.model_validate_json(json.dumps(sample), strict=True)
    restored = model.model_validate_json(value.model_dump_json(), strict=True)
    assert restored.model_dump() == value.model_dump()
    assert json.loads(value.model_dump_json(exclude_unset=True)) == sample


@pytest.mark.parametrize(
    "model, path",
    [
        (c.EmbeddingVector, ("values", 0)),
        (c.StageDescription, ("params_schema", "required", 0)),
        (c.StageDescription, ("display_schema", "properties", "text", "type")),
        (c.StageData, ("fields", "tags", 0, "lang")),
        (c.Candidate, ("scores", "dense")),
        (c.Candidate, ("route_ranks", "dense")),
        (c.Candidate, ("extensions", "ranker", "weights", 0)),
        (c.ChunkSet, ("chunks", 0)),
        (c.Chunk, ("metadata", "tags")),
        (c.Chunk, ("metadata", "tags", 0)),
        (c.Chunk, ("metadata", "tags", 0, "lang")),
    ],
)
def test_nested_values_cannot_change_after_validation(
    model: type[BaseModel], path: tuple
):
    value = model.model_validate_json(json.dumps(SAMPLES[model]), strict=True)
    container = getattr(value, path[0])
    for key in path[1:-1]:
        container = container[key]
    with pytest.raises(TypeError):
        container[path[-1]] = None
