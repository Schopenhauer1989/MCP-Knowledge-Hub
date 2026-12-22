import asyncio
import json

import httpx
import pytest

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import ConfigError, Registry, build_llm, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext, QueryResult
from mcp_knowledge_hub.contracts.generation import (
    Capabilities,
    GenerationOptions,
    GenerationRequest,
    GenerationResult,
    Message,
)

from .test_chat import ALIASES, CREDENTIALS
from .test_llm_rerank import ENV as JUDGE_ENV
from .test_llm_rerank import judge_transport
from .test_remote_retrieval import DOCS, ENV, EXAMPLES, PROFILE, vectors

QUERY = "Tokyo"


@pytest.mark.parametrize(
    ("store", "route"), [("memory", "dense"), ("memory", "bm25"), ("embedded", "dense")]
)
def test_retrieval_contract(tmp_path, store, route):
    check_retrieval(tmp_path, PROFILE, "api", store, route, "judge")


@pytest.mark.parametrize(
    ("store", "route", "reranker"),
    [
        ("memory", "dense", "judge"),
        ("memory", "dense", "cpu"),
        ("embedded", "dense", "cpu"),
        ("memory", "bm25", "cpu"),
    ],
)
def test_local_retrieval_contract(tmp_path, local_model, store, route, reranker):
    check_retrieval(tmp_path, local_model, "bge_local", store, route, reranker)


def check_retrieval(tmp_path, profile, embedding, store, route, reranker):
    env = ENV | JUDGE_ENV
    config = resolve_config(
        profile,
        modules=[PROFILE, EXAMPLES / "rerank.yaml"],
        environ=env,
        cli={
            "workspace": str(tmp_path / "workspace"),
            "features": {"generation": False},
            "active": {
                "embedding": embedding,
                "vector_store": store,
                "reranker": reranker,
            },
            "providers": {"vector_store": {"memory": {"provider": "memory"}}},
            "retrieval": {
                "routes": [{"provider": route, "top_k": 3, "timeout_ms": 5000}],
            },
        },
    )
    with Registry(
        config,
        environ=env,
        embedding_transport=httpx.MockTransport(vectors),
        rerank_transport=judge_transport(
            lambda prompt: json.dumps(list(reversed(prompt["candidates"])))
        ),
    ) as registry:
        _, event = check_retrieval_result(registry, tmp_path, route)
    ranking = event.rerank
    assert ranking
    if reranker == "judge":
        assert [hit.original_rank for hit in ranking.hits] == list(
            range(len(ranking.hits), 0, -1)
        )
        assert all(hit.score is None for hit in ranking.hits)
    else:
        assert all(hit.score is not None for hit in ranking.hits)


def check_retrieval_result(registry: Registry, tmp_path, route):
    source = tmp_path / "corpus"
    source.mkdir()
    for i, text in enumerate(DOCS):
        (source / f"{i}.md").write_text(text)
    events = []
    with registry.workspace() as workspace:
        report = registry.ingest(workspace, source)
        if report.error:
            pytest.fail(report.error.code)
        assert report.status == "published" and report.written == len(DOCS)
        result = registry.search(workspace, QUERY, "default", (events.append,))
        if isinstance(result, ContractError):
            pytest.fail(f"{result.stage}: {result.code}")
        assert isinstance(result, QueryResult) and result.status == "success"
        for item in result.context:
            assert read_evidence(workspace, item.evidence_id, None) == item
    hits = result.retrieval.candidates
    evidence = result.context_result.items
    expected = DOCS if route == "dense" else ["Tokyo", "Tokyo"]
    assert sorted(item.text for item in evidence) == sorted(expected)
    assert len(hits) == len(evidence) == len({item.evidence_id for item in evidence})
    for rank, (hit, item) in enumerate(zip(hits, evidence, strict=True), 1):
        assert hit.stage_rank == rank
        assert set(hit.route_ranks) == {route}
        assert item.chunk_ids == (hit.chunk_id,)
    (event,) = [e for e in events if e.rerank]
    assert event.kind == "success" and event.rerank
    ranking = event.rerank
    assert sorted(hit.original_rank for hit in ranking.hits) == list(
        range(1, len(hits) + 1)
    )
    assert [hit.chunk_id for hit in ranking.hits] == [hit.chunk_id for hit in hits]
    assert {event.stage for event in events if event.kind == "success"} & {
        "dense",
        "bm25",
        "embed_query",
    } == ({"embed_query", "dense"} if route == "dense" else {"bm25"})
    return report, event


@pytest.mark.parametrize("backend", ["fake", *ALIASES])
def test_generation_contract(backend):
    env = {CREDENTIALS[backend]: "fixture-key"} if backend in CREDENTIALS else {}
    profile = PROFILE if backend != "fake" else EXAMPLES / "config/test.yaml"
    sample = resolve_config(
        profile, environ={}, cli={"features": {"generation": False}}
    )
    selected = sample.providers.llm[backend]
    config = resolve_config(
        profile,
        environ=env,
        cli={
            "features": {"generation": True},
            "active": {"llm": "answer"},
            "providers": {"llm": {"answer": selected.model_dump()}},
        },
    )

    def reply(request):
        assert backend != "fake"
        body = json.loads(request.content)
        assert body["messages"] == [{"role": "user", "content": QUERY}]
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Tokyo"}, "finish_reason": "stop"}]
            },
        )

    llm = build_llm(config, environ=env, transport=httpx.MockTransport(reply))
    assert llm.capabilities() == Capabilities(
        streaming=backend != "fake",
        tools=backend != "fake",
        structured_output=backend == "chat",
    )
    request = GenerationRequest(
        model_alias="answer",
        messages=(Message(role="user", content=QUERY),),
        context=ExecutionContext(trace_id="ac09"),
        timeout_ms=1000,
        generation_options=GenerationOptions(max_tokens=16),
    )
    result = asyncio.run(llm.generate(request))
    assert isinstance(result, GenerationResult)
    assert result.text == ("OK" if backend == "fake" else "Tokyo")
    assert result.finish_reason == "stop"
    assert not result.tool_calls and result.usage is None


def test_fixed_reply_rejects_claims_of_unsupported_capabilities():
    with pytest.raises(ConfigError) as error:
        resolve_config(
            EXAMPLES / "config/test.yaml",
            environ={},
            cli={
                "features": {"generation": True},
                "active": {"llm": "fake"},
                "providers": {"llm": {"fake": {"capabilities": {"tools": True}}}},
            },
        )
    assert error.value.path == "providers.llm.fake.capabilities"
