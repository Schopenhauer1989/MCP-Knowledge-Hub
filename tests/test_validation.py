from typing import Any, cast

import pytest

from mcp_knowledge_hub.contracts import Candidate, Query, QueryResult, Trace


@pytest.mark.parametrize(
    "data",
    [
        '{"text":"old","text":"new","collection_id":"a","snapshot_id":"s1"}',
        '{"text":"new","collection_id":"a","snapshot_id":"s1","unexpected":0}',
    ],
)
def test_query_rejects_duplicate_and_unknown_fields(data: str):
    with pytest.raises(ValueError):
        Query.model_validate_json(data)


def test_repeated_route_is_rejected_before_json_decoding_loses_a_score():
    data = b'{"chunk_id":"c","scores":{"dense":0.8,"dense":0.9},"stage_rank":1,"route_ranks":{"dense":1}}'
    with pytest.raises(ValueError, match="duplicate"):
        Candidate.model_validate_json(data)


@pytest.mark.parametrize(
    "extensions",
    [
        {"scores": {"dense": 9}},
        {"ranker": {"chunk_id": "replacement"}},
        {"ranker": {"stage_rank": 2}},
        {"": {"boost": 1}},
    ],
)
def test_extensions_cannot_shadow_candidate_fields(extensions: dict):
    with pytest.raises(ValueError):
        Candidate(
            chunk_id="c",
            scores={"dense": 0.8},
            stage_rank=1,
            route_ranks={"dense": 1},
            extensions=extensions,
        )


def test_plugins_cannot_add_reserved_fields_after_validation():
    candidate = Candidate(
        chunk_id="c",
        scores={"dense": 0.8},
        stage_rank=1,
        route_ranks={"dense": 1},
        extensions={"ranker": {"boost": 1}},
    )
    with pytest.raises(TypeError):
        cast(Any, candidate.extensions["ranker"])["scores"] = {}
    with pytest.raises(TypeError):
        cast(Any, candidate.extensions)["chunk_id"] = {}


@pytest.mark.parametrize(
    "model, data",
    [
        (Trace, {"trace_id": "t1", "status": ""}),
        (
            QueryResult,
            {
                "trace_id": "t1",
                "snapshot_id": "s1",
                "status": "  ",
                "candidates": [],
                "context": [],
            },
        ),
    ],
)
def test_status_cannot_be_blank(model: type[Trace] | type[QueryResult], data: dict):
    with pytest.raises(ValueError, match="status"):
        model.model_validate(data)
