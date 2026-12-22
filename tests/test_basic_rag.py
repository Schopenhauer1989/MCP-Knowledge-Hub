import json
from pathlib import Path

import httpx
import pytest

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import ContractError, QueryResult

from .redaction import SENTINEL, assert_redacted

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
ENV = {"HUB_CHAT_KEY": "example-chat-key"}
QUESTION = "甲乙"


def profile(tmp_path, *, generation=True):
    return resolve_config(
        EXAMPLES / "config/cloud.yaml",
        environ=ENV if generation else {},
        cli={
            "workspace": str(tmp_path / "data"),
            "features": {"generation": generation},
            "models": {"fixed": {"name": "fixed-vector", "revision": "fixture-v1"}},
            "providers": {
                "embedding": {"fixed": {"provider": "fake", "model_ref": "fixed"}},
                "vector_store": {"memory": {"provider": "memory"}},
            },
            "active": {"embedding": "fixed", "vector_store": "memory"},
            "ingestion": {"splitter": {"chunk_size": 5, "overlap": 2}},
            "retrieval": {
                "routes": [{"provider": "dense", "top_k": 10, "timeout_ms": 3000}],
                "context": {"max_tokens": 7},
            },
        },
    )


@pytest.fixture
def indexed(tmp_path):
    source = tmp_path / "input"
    source.mkdir()
    (source / "a.txt").write_text("甲乙🙂丁戊己庚辛壬癸")
    (source / "b.txt").write_text("甲乙🙂丁戊己庚子丑寅")
    config = profile(tmp_path)
    with Registry(config, environ=ENV) as registry, registry.workspace() as workspace:
        registry.ingest(workspace, source)
        yield config, workspace


def citation(item):
    return {
        k: item[k]
        for k in (
            "evidence_id",
            "collection_id",
            "document_version_id",
            "title",
            "source_ranges",
        )
    }


def reply(cite, usage=None, *, content=None, finish_reason="stop"):
    content = content or json.dumps({"answer": "甲乙之后是🙂", "citations": [cite]})
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": content}, "finish_reason": finish_reason}
            ],
            **({"usage": usage} if usage else {}),
        },
    )


@pytest.mark.parametrize(
    "usage",
    [None, {"prompt_tokens": 400, "completion_tokens": 120, "total_tokens": 520}],
)
def test_basic_rag_cites_only_visible_merged_text(indexed, usage):
    config, workspace = indexed
    requests = []
    events = []

    def post(request):
        body = json.loads(request.content)
        requests.append(body)
        prompt = json.loads(body["messages"][-1]["content"])
        return reply(citation(prompt["evidence"][0]), usage)

    with Registry(
        config, environ=ENV, generation_transport=httpx.MockTransport(post)
    ) as registry:
        search = registry.search(workspace, QUESTION, "default")
        assert isinstance(search, QueryResult)
        (item,) = search.context
        assert item.text == "甲乙🙂丁戊己庚" and item.truncated
        assert len(search.candidates) > len(item.chunk_ids) > 1
        result = registry.ask(workspace, QUESTION, "default", (events.append,))

    assert not isinstance(result, ContractError)
    assert result.trace_id and result.status == "complete"
    assert result.answer == "甲乙之后是🙂"
    assert result.evidence == search.context
    assert len([e for e in events if e.stage == "context" and e.kind == "success"]) == 1
    (body,) = requests
    visible = item.model_dump(mode="json")
    assert json.loads(body["messages"][-1]["content"]) == {
        "question": QUESTION,
        "evidence": [visible],
    }
    assert "辛壬癸" not in str(body) and "子丑寅" not in str(body)
    (cite,) = result.citations
    assert cite.model_dump(mode="json") == citation(visible)
    root = events[-1]
    assert root.stage == "root" and root.answer.status == "complete"
    assert (
        root.answer.citations == (cite.evidence_id,)
        and root.answer.usage == result.usage
    )
    assert_redacted(events, sentinels=(result.answer, item.text))
    assert read_evidence(workspace, cite.evidence_id, ["default"]) == item
    assert cite.source_ranges[0].end == 7 and cite.title in {"a.txt", "b.txt"}
    assert result.model_dump(mode="json")["usage"] == (
        {"input_tokens": 400, "output_tokens": 120, "total_tokens": 520}
        if usage
        else None
    )


@pytest.mark.parametrize(
    "fault",
    [
        "evidence_id",
        "collection_id",
        "document_version_id",
        "title",
        "clipped",
        "page",
        "missing",
        "malformed",
        "interrupted",
    ],
)
def test_answer_rejects_unseen_or_unverifiable_citations(indexed, fault):
    config, workspace = indexed

    def post(request):
        prompt = json.loads(json.loads(request.content)["messages"][-1]["content"])
        cite = citation(prompt["evidence"][0])
        if fault == "clipped":
            cite["source_ranges"][0]["end"] = 10
        elif fault == "page":
            cite["source_ranges"][0]["page"] = 1
        elif fault == "missing":
            del cite["source_ranges"]
        elif fault == "evidence_id":
            cite[fault] = "f" * 64 + ":" + "e" * 64
        elif fault == "malformed":
            return reply(cite, content="unverified answer")
        elif fault == "interrupted":
            return reply(cite, finish_reason="length")
        else:
            cite[fault] = "f" * 64
        return reply(cite)

    with Registry(
        config, environ=ENV, generation_transport=httpx.MockTransport(post)
    ) as registry:
        result = registry.ask(workspace, QUESTION, "default")
    assert isinstance(result, ContractError)
    assert result.code == "INVALID_ANSWER" and result.trace_id
    assert "unverified answer" not in result.model_dump_json()
    assert "甲乙" not in result.model_dump_json()


def test_no_evidence_stops_before_generation(indexed):
    config, workspace = indexed
    requests = []

    def post(request):
        requests.append(request)
        return httpx.Response(500)

    with Registry(
        config, environ=ENV, generation_transport=httpx.MockTransport(post)
    ) as registry:
        events = []
        result = registry.ask(
            workspace,
            QUESTION,
            "default",
            (events.append,),
            filters={"source_key": "missing.txt"},
        )
    assert not requests
    assert not isinstance(result, ContractError)
    assert result.status == "insufficient" and result.trace_id
    assert result.answer is None and result.usage is None
    assert result.citations == result.evidence == ()
    assert events[-1].answer.status == "insufficient"
    assert events[-1].answer.usage is None and not events[-1].answer.citations


@pytest.mark.parametrize(
    ("fault", "code"),
    [(503, "SERVICE_UNAVAILABLE"), ("exception", "GENERATION_FAILED")],
)
def test_failed_generation_reports_a_safe_diagnostic_on_the_root_trace(
    indexed, fault, code
):
    config, workspace = indexed
    events = []

    def post(request):
        if fault == "exception":
            raise RuntimeError(SENTINEL)
        return httpx.Response(503, text=SENTINEL)

    with Registry(
        config, environ=ENV, generation_transport=httpx.MockTransport(post)
    ) as registry:
        result = registry.ask(workspace, QUESTION, "default", (events.append,))
    assert isinstance(result, ContractError) and result.code == code
    assert result.stage == "generation"
    assert result.trace_id and {e.trace_id for e in events} == {result.trace_id}
    assert_redacted(result, *events)
    assert any(e.stage == "generation" and e.kind == "failed" for e in events)
    assert events[-1].stage == "root" and events[-1].kind == "failed"
    assert events[-1].answer.status == "error" and not events[-1].answer.citations


def test_disabled_generation_requires_no_answer_credentials_or_calls(indexed, tmp_path):
    from mcp_knowledge_hub.bootstrap import ConfigError

    _, workspace = indexed
    config = profile(tmp_path, generation=False)
    with Registry(config, environ={}) as registry:
        result = registry.search(workspace, QUESTION, "default")
        assert isinstance(result, QueryResult) and result.context
        with pytest.raises(ConfigError, match="features.generation"):
            registry.ask(
                workspace, QUESTION, "default", filters={"source_key": "missing.txt"}
            )
