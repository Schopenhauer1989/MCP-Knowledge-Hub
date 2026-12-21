import json
import subprocess
import sys
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest

from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import (
    Candidate,
    ContractError,
    ExecutionContext,
    TraceEvent,
)
from mcp_knowledge_hub.observability import EventDispatcher, Tracer

from .redaction import assert_redacted

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PROFILE = EXAMPLES / "config/local.yaml"
CANDIDATES = tuple(
    Candidate(
        chunk_id=c * 64,
        route_ranks={"dense": i},
        scores={"dense": 1 / i},
        stage_rank=i,
        extensions={"rrf": {"score": 1 / (60 + i)}},
    )
    for i, c in enumerate("abc", 1)
)


def test_disabled_passes_through_without_weights_text_or_cutoff():
    config = resolve_config(
        PROFILE, environ={}, cli={"retrieval": {"reranker": {"top_k": 1}}}
    )
    with Registry(config) as registry:
        result, end = run(registry.reranker(), texts={})
    assert not isinstance(result, ContractError)
    assert result.status == end.kind == "skipped"
    assert result.candidates == CANDIDATES


def enabled(**options):
    return resolve_config(
        PROFILE,
        modules=[EXAMPLES / "rerank.yaml"],
        environ={},
        cli={
            "providers": {"reranker": {"cpu": {"path": "missing"}}},
            "retrieval": {"reranker": {"top_k": 2, **options}},
        },
    )


TEXTS = {
    c.chunk_id: text
    for c, text in zip(CANDIDATES, ("low", "medium", "high"), strict=True)
}


def with_scorer(registry, score):
    return replace(
        registry.reranker(), borrow=lambda: nullcontext(score), revision="fixture-v1"
    )


def run(reranker, candidates=CANDIDATES, texts=TEXTS, ctx=None):
    events: list[TraceEvent] = []
    ctx = ctx or ExecutionContext(trace_id="test")
    result = Tracer().trace(
        ctx,
        EventDispatcher(events.append),
        lambda root: reranker.rerank(
            "question", candidates, texts=texts, context=ctx, parent=root
        ),
    )
    start, end = [e for e in events if e.stage == "rerank"]
    assert start.kind == "start"
    assert end.duration_ms is not None and end.duration_ms >= 0
    return result, end


def test_global_ranking_preserves_identity_and_traces_cutoff():
    batches = []

    def score(query, texts):
        batches.append((query, texts))
        return [{"low": -1.0, "medium": 0.25, "high": 2.0}[text] for text in texts]

    with Registry(enabled()) as registry:
        result, end = run(with_scorer(registry, score))
    assert not isinstance(result, ContractError)
    assert batches == [("question", ("low", "medium")), ("question", ("high",))]
    assert result.status == end.kind == "success"
    assert [c.chunk_id for c in result.candidates] == ["c" * 64, "b" * 64]
    first, second = result.candidates
    assert (first.stage_rank, second.stage_rank) == (1, 2)
    assert first.route_ranks == CANDIDATES[2].route_ranks
    assert first.scores == CANDIDATES[2].scores
    assert first.extensions["rrf"] == CANDIDATES[2].extensions["rrf"]
    assert first.extensions["rerank"] == {"original_rank": 3, "score": 2.0}
    assert end.rerank is not None and end.rerank.top_k == 2
    assert [
        (h.chunk_id, h.original_rank, h.score, h.rank, h.drop_reason)
        for h in end.rerank.hits
    ] == [
        ("c" * 64, 3, 2.0, 1, None),
        ("b" * 64, 2, 0.25, 2, None),
        ("a" * 64, 1, -1.0, 3, "top_k"),
    ]
    assert_redacted(end, sentinels=("question", "medium"))


def test_missing_model_is_failure_while_empty_input_succeeds():
    with Registry(enabled()) as registry:
        result, end = run(registry.reranker(), ())
        assert not isinstance(result, ContractError)
        assert result.status == end.kind == "success"
        assert result.candidates == ()
        result, end = run(registry.reranker())
    assert isinstance(result, ContractError)
    assert (result.stage, result.code, result.trace_id) == (
        "rerank",
        "MODEL_UNAVAILABLE",
        "test",
    )
    assert end.kind == "failed" and end.error and end.error.code == result.code
    assert end.rerank is None
    assert end.component_version == enabled().models["rank"].revision


@pytest.mark.parametrize("policy", ["fail", "fallback"])
def test_timeout_does_not_wait_for_or_publish_partial_scores(policy):
    blocked, release = Event(), Event()

    def score(query, texts):
        if "high" in texts:
            blocked.set()
            release.wait(3)
        return [1.0] * len(texts)

    with Registry(enabled(timeout_ms=100, on_error=policy)) as registry:
        try:
            result, end = run(with_scorer(registry, score))
            assert blocked.is_set()
            assert end.duration_ms is not None and end.duration_ms < 1500
            assert end.error and end.error.code == "TIMEOUT"
            assert end.rerank is None
            if policy == "fail":
                assert isinstance(result, ContractError)
                assert result.code == "TIMEOUT" and end.kind == "timeout"
            else:
                assert not isinstance(result, ContractError)
                assert result.status == end.kind == "degraded"
                assert result.error and result.error.code == "TIMEOUT"
                assert result.candidates == CANDIDATES
        finally:
            release.set()


@pytest.mark.parametrize(
    "scores", [[1.0], [0.1, 0.2, 0.3], [float("nan"), 0.3], [1.0, float("inf")]]
)
def test_invalid_batch_never_attaches_untrusted_scores(scores):
    with Registry(enabled(on_error="fallback")) as registry:
        result, end = run(with_scorer(registry, lambda query, texts: scores))
    assert not isinstance(result, ContractError)
    assert result.status == end.kind == "degraded"
    assert result.candidates == CANDIDATES
    assert end.error and end.error.code == "INVALID_SCORES"
    assert end.rerank is None


@pytest.mark.parametrize("case", ["duplicate", "missing", "inference"])
def test_invalid_identity_or_provider_failure_is_diagnostic(case):
    def score(query, texts):
        raise RuntimeError("private question")

    candidates = CANDIDATES * 2 if case == "duplicate" else CANDIDATES
    texts = {} if case == "missing" else TEXTS
    with Registry(enabled()) as registry:
        result, end = run(
            with_scorer(registry, score),
            candidates,
            texts,
        )
    assert isinstance(result, ContractError)
    assert result.code == (
        "RERANK_FAILED" if case == "inference" else "INVALID_CANDIDATES"
    )
    assert end.error == result and end.kind == "failed"
    assert_redacted(result, end, sentinels=("private",))


@pytest.mark.parametrize("when", ["before", "during_failure"])
def test_cancelled_request_never_falls_back_to_success(when):
    ctx = ExecutionContext(trace_id="cancelled")
    if when == "before":
        ctx.cancellation.set()

    def score(query, texts):
        ctx.cancellation.set()
        raise RuntimeError

    with Registry(enabled(on_error="fallback")) as registry:
        result, end = run(with_scorer(registry, score), ctx=ctx)
    assert isinstance(result, ContractError)
    assert result.code == "CANCELLED" and end.kind == "cancelled"


def test_tied_short_list_preserves_safe_ids_and_redacts_sensitive_ones():
    candidates = tuple(
        c.model_copy(update={"chunk_id": key})
        for c, key in zip(CANDIDATES, ("c", "a", "secret-token"), strict=True)
    )
    texts = {c.chunk_id: "duplicate text" for c in candidates}
    with Registry(enabled(top_k=5)) as registry:
        reranker = with_scorer(registry, lambda query, batch: [0.5] * len(batch))
        result, end = run(reranker, candidates, texts)
    assert not isinstance(result, ContractError)
    assert [c.chunk_id for c in result.candidates] == ["c", "a", "secret-token"]
    assert not end.incomplete and end.rerank
    assert [h.chunk_id for h in end.rerank.hits[:2]] == ["c", "a"]
    assert_redacted(end, sentinels=("secret-token",))


def test_offline_rerank_smoke(local_model: Path, record_testsuite_property):
    report = json.loads(
        subprocess.check_output(
            [sys.executable, str(EXAMPLES / "check_rerank.py")],
            text=True,
        )
    )
    config = resolve_config(local_model, modules=[EXAMPLES / "rerank.yaml"], environ={})
    model = report["model"]
    assert model == config.summary["components"]["reranker"]
    assert report["batch_size"] == 2
    assert report["duration_ms"] >= 0
    assert report["output"][0] == "c" * 64
    assert sorted(report["output"]) == [c.chunk_id for c in CANDIDATES]
    record_testsuite_property(
        "rerank",
        f"{model['model']}@{model['revision']} batch_size={report['batch_size']} "
        f"duration_ms={report['duration_ms']:.2f} output={','.join(report['output'])}",
    )
