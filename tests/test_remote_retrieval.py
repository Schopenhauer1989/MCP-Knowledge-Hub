import json
from pathlib import Path

import httpx
import pytest

from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PROFILE = EXAMPLES / "config/cloud.yaml"
ENV = {"HUB_EMBED_KEY": "fixture-key"}
CTX = ExecutionContext(trace_id="remote")
DOCS = ["Tokyo", "Paris", "Tokyo"]
ROWS = {"Tokyo": [3, 4], "Paris": [0, 2]}


def remote(**overrides):
    return resolve_config(
        PROFILE,
        environ=ENV,
        cli={
            "active": {"embedding": "api", "vector_store": "memory"},
            "providers": {
                "vector_store": {"memory": {"provider": "memory"}},
                **overrides.pop("providers", {}),
            },
            "workspace": ":temporary:",
            "features": {"generation": False},
            **overrides,
        },
    )


def vectors(request):
    body = json.loads(request.content)
    assert str(request.url) == "https://embed.example.invalid/v1/embeddings"
    assert request.headers["authorization"] == "Bearer fixture-key"
    assert body["model"] == "vector-model"
    return httpx.Response(
        200,
        json={
            "model": body["model"],
            "data": [
                {"index": i, "embedding": ROWS[text]}
                for i, text in reversed(list(enumerate(body["input"])))
            ],
        },
    )


def test_remote_vectors_restore_order_and_share_query_space():
    with Registry(
        remote(), environ=ENV, embedding_transport=httpx.MockTransport(vectors)
    ) as registry:
        encoder = registry.embedding()
        docs = encoder.embed_documents(DOCS, CTX)
        assert not isinstance(docs, ContractError)
        assert [d.values for d in docs] == [(0.6, 0.8), (0, 1), (0.6, 0.8)]
        assert all(d.space.dimension == 2 for d in docs)
        assert all(d.space.provider == "remote" for d in docs)
        for text, doc in zip(DOCS, docs, strict=True):
            assert encoder.embed_query(text, CTX, expected_space=doc.space) == doc


@pytest.mark.parametrize(
    "change",
    [
        {"model": "other"},
        {"error": {"message": "fixture-key"}},
        {"data": []},
        {"data": [{"index": 0, "embedding": [1, 2]}]},
        {"data": [{"index": 0, "embedding": [1, 2]}] * 2},
        {"index": 2},
        {"index": -1},
        {"index": False},
        {"embedding": [True, 0]},
        {"embedding": [0, 0]},
        {"embedding": [0, 1, 2]},
        {"embedding": ["1", 0]},
    ],
)
def test_malformed_batch_never_returns_partial_vectors(change):
    def respond(request):
        body = vectors(request).json()
        if change.keys() & {"index", "embedding"}:
            body["data"][1].update(change)
        else:
            body.update(change)
        return httpx.Response(200, json=body)

    with Registry(
        remote(), environ=ENV, embedding_transport=httpx.MockTransport(respond)
    ) as registry:
        error = registry.embedding().embed_documents(DOCS[:2], CTX)
        assert isinstance(error, ContractError)
        assert error.code in {"INVALID_OUTPUT", "DIMENSION_MISMATCH"}
        assert "fixture-key" not in error.model_dump_json()


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "REQUEST_REJECTED", False),
        (429, "RATE_LIMITED", True),
        (500, "SERVICE_UNAVAILABLE", True),
    ],
)
def test_remote_http_errors_are_safe(status, code, retryable):
    with Registry(
        remote(),
        environ=ENV,
        embedding_transport=httpx.MockTransport(
            lambda _: httpx.Response(status, text="private fixture-key")
        ),
    ) as registry:
        error = registry.embedding().embed_query("private", CTX)
        assert isinstance(error, ContractError)
        assert (error.stage, error.code, error.retryable) == (
            "embed_query",
            code,
            retryable,
        )
        assert "private" not in error.model_dump_json()
        assert "fixture-key" not in error.model_dump_json()


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"models": {"vector": {"revision": "v2"}}}, "SPACE_MISMATCH"),
        (
            {
                "providers": {
                    "embedding": {"api": {"endpoint": "https://other.invalid"}}
                }
            },
            "SPACE_MISMATCH",
        ),
        ({"providers": {"embedding": {"api": {"dimension": 3}}}}, "DIMENSION_MISMATCH"),
    ],
)
def test_hybrid_search_requires_rebuild_before_using_changed_space(
    tmp_path, change, code
):
    source = tmp_path / "guide.md"
    source.write_text("Paris")
    config = remote(workspace=str(tmp_path))
    with (
        Registry(
            config, environ=ENV, embedding_transport=httpx.MockTransport(vectors)
        ) as registry,
        registry.workspace() as workspace,
    ):
        registry.ingest(workspace, source)
        original = registry.search(workspace, "Paris", "default")
        assert not isinstance(original, ContractError) and original.status == "success"
        with Registry(
            remote(workspace=str(tmp_path), **change),
            environ=ENV,
            embedding_transport=httpx.MockTransport(
                lambda _: pytest.fail("unexpected request")
            ),
        ) as changed:
            mismatch = changed.search(workspace, "Paris", "default")
            assert isinstance(mismatch, ContractError)
            assert mismatch.code == code and "rebuild" in mismatch.safe_message
