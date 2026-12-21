from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import build_fusion, resolve_config
from mcp_knowledge_hub.contracts import Candidate


def hit(route: str, chunk_id: str, rank: int, score: float) -> Candidate:
    return Candidate(
        chunk_id=chunk_id,
        route_ranks={route: rank},
        scores={route: score},
        stage_rank=rank,
    )


def test_common_chunk_wins_and_keeps_each_routes_evidence():
    config = resolve_config(Path("examples/config/demo.yaml"), environ={})
    result = build_fusion(config).fuse(
        {
            "dense": [hit("dense", "A", 1, 0.9), hit("dense", "B", 2, 0.4)],
            "bm25": [hit("bm25", "B", 1, 30), hit("bm25", "C", 2, 20)],
        }
    )

    assert [(c.chunk_id, c.stage_rank) for c in result] == [
        ("B", 1),
        ("A", 2),
        ("C", 3),
    ]
    winner, dense_only, _ = result
    assert winner.route_ranks == {"dense": 2, "bm25": 1}
    assert winner.scores == {"dense": 0.4, "bm25": 30}
    assert winner.extensions["rrf"]["score"] == pytest.approx(1 / 62 + 1 / 61)
    assert winner.extensions["rrf"]["contributions"] == {
        "dense": 1 / 62,
        "bm25": 1 / 61,
    }
    assert dense_only.extensions["rrf"]["contributions"] == {"dense": 1 / 61}


def test_single_route_counts_only_the_best_occurrence_without_renumbering():
    config = resolve_config(Path("examples/config/demo.yaml"), environ={})
    dense = [
        hit("dense", "B", 1, 0.9),
        hit("dense", "B", 2, 0.7),
        hit("dense", "A", 3, 0.5),
    ]
    fusion = build_fusion(config)
    best, other = fusion.fuse({"dense": dense})
    assert best.chunk_id == "B"
    assert best.scores == {"dense": 0.9}
    assert best.route_ranks == {"dense": 1}
    assert best.extensions["rrf"]["score"] == 1 / 61
    assert other.route_ranks == {"dense": 3}
    assert other.stage_rank == 2
    assert fusion.fuse({"dense": dense[::-1], "bm25": []}) == (best, other)


def test_empty_routes_have_no_candidates():
    config = resolve_config(Path("examples/config/demo.yaml"), environ={})
    fusion = build_fusion(config)
    assert fusion.fuse({}) == ()
    assert fusion.fuse({"dense": [], "bm25": []}) == ()


def test_equal_scores_and_best_ranks_use_chunk_id_regardless_of_route_order():
    config = resolve_config(Path("examples/config/demo.yaml"), environ={})
    fusion = build_fusion(config)
    dense = [hit("dense", "Z", 1, 0.9), hit("dense", "A", 2, 0.7)]
    sparse = [hit("bm25", "A", 1, 10), hit("bm25", "Z", 2, 9)]
    result = fusion.fuse({"dense": dense, "bm25": sparse})
    assert [c.chunk_id for c in result] == ["A", "Z"]
    assert fusion.fuse({"bm25": sparse, "dense": dense}) == result


def test_mathematically_equal_scores_prefer_the_best_single_rank_before_id():
    config = resolve_config(
        Path("examples/config/demo.yaml"),
        environ={},
        cli={"retrieval": {"fusion": {"rank_constant": 2}}},
    )
    result = build_fusion(config).fuse(
        {
            "dense": [hit("dense", "Z", 1, 0.9), hit("dense", "A", 3, 0.8)],
            "bm25": [hit("bm25", "A", 3, 9), hit("bm25", "Z", 13, 4)],
        }
    )
    assert [c.chunk_id for c in result] == ["Z", "A"]
    assert [c.extensions["rrf"]["score"] for c in result] == [0.4, 0.4]


def test_configured_limit_applies_after_combining_all_route_contributions():
    config = resolve_config(
        Path("examples/config/demo.yaml"),
        environ={},
        cli={"retrieval": {"fusion": {"top_k": 2}}},
    )
    fusion = build_fusion(config)
    routes = {
        "dense": [
            hit("dense", "A", 1, 0.9),
            hit("dense", "C", 2, 0.7),
            hit("dense", "B", 3, 0.4),
        ],
        "bm25": [
            hit("bm25", "D", 1, 10),
            hit("bm25", "E", 2, 9),
            hit("bm25", "B", 3, 7),
        ],
    }
    result = fusion.fuse(routes)
    assert [c.chunk_id for c in result] == ["B", "A"]
    assert fusion.fuse(routes, limit=1) == result[:1]
    assert fusion.fuse(routes, limit=3) == result
