import os
from pathlib import Path
from threading import BoundedSemaphore

import httpx
import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, Registry, resolve_config

from .test_provider_matrix import check_retrieval_result
from .test_remote_retrieval import DOCS


def live_registry(config, budget: int):
    if budget < 1:
        pytest.fail("Live retrieval requires a positive request budget")
    remaining = BoundedSemaphore(budget)

    def reserve():
        if not remaining.acquire(blocking=False):
            pytest.fail("Live retrieval request budget exhausted")

    class EmbeddingTransport(httpx.HTTPTransport):
        def handle_request(self, request):
            reserve()
            return super().handle_request(request)

    class RerankTransport(httpx.AsyncHTTPTransport):
        async def handle_async_request(self, request):
            reserve()
            return await super().handle_async_request(request)

    return Registry(
        config,
        embedding_transport=EmbeddingTransport(trust_env=False),
        rerank_transport=RerankTransport(trust_env=False),
    )


@pytest.mark.remote
def test_retrieval_live(tmp_path, record_testsuite_property):
    profile = os.getenv("HUB_LIVE_RETRIEVAL_PROFILE")
    budget = os.getenv("HUB_LIVE_RETRIEVAL_MAX_REQUESTS")
    if not profile or not budget:
        pytest.skip(
            "retrieval unverified, explicit profile and request budget required"
        )
    try:
        config = resolve_config(
            Path(profile),
            cli={
                "workspace": str(tmp_path / "workspace"),
                "features": {
                    "agent": False,
                    "generation": False,
                    "observability": True,
                },
                "active": {"vector_store": "memory"},
                "providers": {"vector_store": {"memory": {"provider": "memory"}}},
                "retrieval": {
                    "routes": [
                        {"provider": "dense", "top_k": len(DOCS), "timeout_ms": 5000}
                    ],
                    "reranker": {
                        "enabled": True,
                        "top_k": len(DOCS),
                        "on_error": "fail",
                    },
                },
            },
        )
    except ConfigError as exc:
        if exc.path.endswith(".api_key_env"):
            pytest.skip("retrieval unverified, credential required")
        raise
    assert config.components["embedding"].provider == "remote"
    assert config.components["reranker"].provider == "llm"
    with live_registry(config, int(budget)) as registry:
        report, event = check_retrieval_result(registry, tmp_path, "dense")
        dimension = registry.embedding().space.dimension
    assert event.rerank and event.duration_ms is not None
    assert all(hit.score is None for hit in event.rerank.hits)
    ranks = [hit.original_rank for hit in event.rerank.hits]
    record_testsuite_property(
        "live_retrieval",
        f"encoded={report.encoded} dimension={dimension} "
        f"original_ranks={ranks} rerank_ms={event.duration_ms:.2f}",
    )
