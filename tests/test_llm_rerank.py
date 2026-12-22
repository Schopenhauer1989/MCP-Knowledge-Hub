import json

import httpx
import pytest

from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import ContractError

from .redaction import assert_redacted
from .test_rerank import CANDIDATES, EXAMPLES, TEXTS, run

ENV = {"HUB_JUDGE_KEY": "judge-key"}


def judge(respond, *, policy="fail", **overrides):
    config = resolve_config(
        EXAMPLES / "config/cloud.yaml",
        environ=ENV,
        cli={
            "active": {"reranker": "judge"},
            "features": {"generation": False},
            "retrieval": {
                "reranker": {"enabled": True, "top_k": 1, "on_error": policy}
            },
            **overrides,
        },
    )

    return Registry(config, environ=ENV, rerank_transport=judge_transport(respond))


def judge_transport(respond):
    def post(request):
        body = json.loads(request.content)
        assert str(request.url) == "https://judge.example.invalid/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer judge-key"
        assert body["model"] == "chat-model"
        prompt = json.loads(body["messages"][-1]["content"])
        content = respond(prompt)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}]
            },
        )

    return httpx.MockTransport(post)


def test_rerank_only_validates_whole_order_before_cutoff():
    def respond(prompt):
        assert prompt == {"query": "question", "candidates": TEXTS}
        return json.dumps(list(reversed(TEXTS)))

    with judge(respond) as registry:
        result, end = run(registry.reranker(), texts={**TEXTS, "outside": "excluded"})
    assert not isinstance(result, ContractError)
    assert result.status == end.kind == "success"
    (first,) = result.candidates
    assert first.chunk_id == CANDIDATES[2].chunk_id
    assert first.extensions["rerank"] == {"original_rank": 3, "score": None}
    assert end.rerank and [
        (hit.original_rank, hit.rank, hit.score, hit.drop_reason)
        for hit in end.rerank.hits
    ] == [(3, 1, None, None), (2, 2, None, "top_k"), (1, 3, None, "top_k")]


@pytest.mark.parametrize("policy", ["fail", "fallback"])
@pytest.mark.parametrize("fault", ["missing", "duplicate", "forged", "malformed"])
def test_search_never_exposes_an_invalid_permutation(tmp_path, policy, fault):
    def respond(prompt):
        ids = list(prompt["candidates"])
        assert len(ids) == 3
        if fault == "malformed":
            return "not JSON"
        if fault == "missing":
            ids.pop()
        else:
            ids[-1] = ids[0] if fault == "duplicate" else "f" * 64
        return json.dumps(ids)

    settings = {
        "workspace": str(tmp_path / "data"),
        "models": {"fixed": {"name": "fixed-vector", "revision": "fixture-v1"}},
        "providers": {
            "embedding": {"fixed": {"provider": "fake", "model_ref": "fixed"}},
            "vector_store": {"memory": {"provider": "memory"}},
        },
        "active": {"embedding": "fixed", "vector_store": "memory", "reranker": "judge"},
        "features": {"generation": False},
    }
    config = resolve_config(EXAMPLES / "config/cloud.yaml", environ={}, cli=settings)
    with Registry(config) as baseline, baseline.workspace() as workspace:
        baseline.ingest(workspace, EXAMPLES / "corpus/guide.md")
        original = baseline.search(workspace, "连接", "default")
        assert not isinstance(original, ContractError) and len(original.candidates) == 3
        with judge(respond, policy=policy, **settings) as registry:
            result = registry.search(workspace, "连接", "default")
    if policy == "fail":
        assert (
            isinstance(result, ContractError) and result.code == "INVALID_PERMUTATION"
        )
    else:
        assert not isinstance(result, ContractError)
        assert result.status == "degraded" and not result.evaluation_eligible
        assert result.warnings == ("rerank: INVALID_PERMUTATION",)
        assert result.candidates == original.candidates
        assert result.context == original.context


def test_provider_timeout_preserves_retryable_error_and_stage():
    def respond(prompt):
        raise httpx.ReadTimeout("private")

    with judge(respond) as registry:
        result, end = run(registry.reranker())
        assert isinstance(result, ContractError)
        assert (result.stage, result.code, result.retryable) == (
            "rerank",
            "TIMEOUT",
            True,
        )
        assert_redacted(result, end, sentinels=("private", "judge-key"))
