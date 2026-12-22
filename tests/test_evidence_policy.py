import asyncio
import json

import pytest
from mcp_knowledge_hub_agent.policy import LLMAssessor, assess_evidence

from mcp_knowledge_hub.contracts.documents import SourceRange
from mcp_knowledge_hub.contracts.execution import ContractError
from mcp_knowledge_hub.contracts.generation import Message
from mcp_knowledge_hub.contracts.query import Candidate, ContextItem, QueryResult


class Model:
    def __init__(self, reply: str = ""):
        self.reply = reply
        self.requests: list[tuple[Message, ...]] = []

    async def generate(self, messages: tuple[Message, ...]) -> str:
        self.requests.append(messages)
        return self.reply


def test_empty_context_stops_before_semantic_judgment():
    model = Model()
    result = asyncio.run(
        assess_evidence("价格？", (), assessor=LLMAssessor(model.generate))
    )
    assert result.status == "insufficient"
    assert result.evidence_ids == ()
    assert result.missing_aspects == ("价格？",)
    assert not model.requests


def item(key: str, text: str, title: str = "报价单") -> ContextItem:
    return ContextItem(
        evidence_id=key,
        collection_id="public",
        document_version_id=f"version-{key}",
        source_ranges=(SourceRange(block_id=key, start=0, end=len(text)),),
        title=title,
        chunk_ids=(f"chunk-{key}",),
        text=text,
        truncated=False,
    )


@pytest.mark.parametrize(
    ("question", "gap"),
    [
        ("“蓝莓”多少钱？", "蓝莓"),
        ("《采购单》列出了哪些价格？", "采购单"),
        ("2026年苹果多少钱？", "2026年"),
        ("2025-01-14 苹果多少钱？", "2025-01-14"),
    ],
)
def test_explicit_constraint_missing_rules_out_the_only_hit(question, gap):
    model = Model()
    result = asyncio.run(
        assess_evidence(
            question,
            (item("a", "2025年苹果五元"),),
            assessor=LLMAssessor(model.generate),
        )
    )
    assert result.status == "insufficient"
    assert result.evidence_ids == ()
    assert result.missing_aspects == (gap,)
    assert result.suggested_query == gap
    assert not model.requests


def judgment(*ids: str, missing: tuple[str, ...] = (), query: str | None = None) -> str:
    return json.dumps(
        {
            "sufficient": not missing,
            "missing_aspects": missing,
            "evidence_ids": ids,
            "suggested_query": query,
        }
    )


def test_complete_requires_semantic_support_inside_all_explicit_constraints():
    model = Model(judgment("a"))
    context = (
        item("a", "2025年苹果五元"),
        item("b", "2026年苹果七元"),
        item("c", "2025年苹果五元", title="旧报价单"),
        item("d", "2025年蓝莓三元"),
    )
    question = "2025年《报价单》中的“苹果”价格？"
    result = asyncio.run(
        assess_evidence(question, context, assessor=LLMAssessor(model.generate))
    )
    assert result.status == "complete"
    assert result.evidence_ids == ("a",)
    assert result.missing_aspects == ()
    assert result.suggested_query is None
    [messages] = model.requests
    assert json.loads(messages[-1].content) == {
        "question": question,
        "evidence": [{"evidence_id": "a", "title": "报价单", "text": "2025年苹果五元"}],
    }


@pytest.mark.parametrize("policy", ["partial", "strict"])
def test_high_ranked_unrelated_hit_supports_no_answer(policy):
    model = Model(judgment(missing=("保修时长",), query="保修时长"))
    ranked = QueryResult(
        trace_id="root",
        snapshot_id="snapshot",
        status="success",
        candidates=(
            Candidate(
                chunk_id="chunk-top",
                route_ranks={"dense": 1},
                scores={"dense": 0.999},
                stage_rank=1,
            ),
        ),
        context=(item("top", "苹果五元"),),
    )
    result = asyncio.run(
        assess_evidence(
            "保修多久？",
            ranked.context,
            assessor=LLMAssessor(model.generate),
            policy=policy,
        )
    )
    assert "0.999" not in model.requests[0][-1].content
    assert result.status == "insufficient"
    assert result.evidence_ids == ()
    assert result.missing_aspects == ("保修时长",)
    assert result.suggested_query == "保修时长"


def test_only_the_supported_part_is_available_unless_strict():
    question = "苹果和蓝莓各多少钱？"
    context = (item("a", "苹果五元"), item("b", "运费两元"))
    assessor = LLMAssessor(
        Model(judgment("a", missing=("蓝莓价格",), query="蓝莓价格")).generate
    )
    partial = asyncio.run(assess_evidence(question, context, assessor=assessor))
    assert partial.status == "partial"
    assert partial.evidence_ids == ("a",)
    strict = asyncio.run(
        assess_evidence(question, context, assessor=assessor, policy="strict")
    )
    assert strict.status == "insufficient"
    assert strict.evidence_ids == ()
    for result in (partial, strict):
        assert result.missing_aspects == ("蓝莓价格",)
        assert result.suggested_query == "蓝莓价格"


def test_semantic_support_cannot_erase_an_explicit_gap():
    assessor = LLMAssessor(Model(judgment("a")).generate)
    result = asyncio.run(
        assess_evidence(
            "“苹果”和“蓝莓”各多少钱？", (item("a", "苹果五元"),), assessor=assessor
        )
    )
    assert result.status == "partial"
    assert result.evidence_ids == ("a",)
    assert result.missing_aspects == ("蓝莓",)
    assert result.suggested_query == "蓝莓"


@pytest.mark.parametrize(
    "reply",
    [
        "{",
        '{"sufficient":true}',
        judgment("a").replace("true", '"true"'),
        judgment("a").replace("true", 'false,"sufficient":true'),
        judgment(),
        judgment("unseen"),
        judgment("a", "outside-access"),
        judgment("a", "a"),
        judgment("a", missing=(" ",)),
        judgment("a", missing=("苹果价格",), query="运费"),
        judgment("a", missing=("苹果价格",), query="苹果价格 运费"),
        judgment("a", query="运费"),
        judgment("a", missing=("苹果价格",)).replace("false", "true"),
        judgment("a").replace("true", "false"),
    ],
)
def test_invalid_semantic_response_degrades_without_losing_the_trusted_gap(reply):
    model = Model(reply)
    result = asyncio.run(
        assess_evidence(
            "“苹果”和“蓝莓”各多少钱？",
            (item("a", "苹果五元"),),
            assessor=LLMAssessor(model.generate),
        )
    )
    assert result.degraded
    assert result.status == "insufficient"
    assert not result.evidence_ids
    assert result.missing_aspects == ("蓝莓",)
    assert result.suggested_query == "蓝莓"


@pytest.mark.parametrize(
    ("sources", "valid"),
    [
        (["a", "b"], True),
        (["a", "hidden"], False),
        (["a", "a"], False),
        (["a"], False),
    ],
)
def test_contradictions_require_distinct_visible_sources(sources, valid):
    model = Model(
        json.dumps(
            {
                "sufficient": False,
                "missing_aspects": [],
                "suggested_query": None,
                "evidence_ids": [],
                "conflicting_ids": sources,
            }
        )
    )
    context = (item("a", "苹果五元"), item("b", "苹果六元"), item("c", "运费两元"))
    result = asyncio.run(
        assess_evidence(
            "苹果多少钱？",
            context,
            assessor=LLMAssessor(model.generate),
            policy="strict",
        )
    )
    if valid:
        assert result.status == "conflicting"
        assert result.evidence_ids == ("a", "b")
        assert result.suggested_query is None and not result.degraded
    else:
        assert result.status == "insufficient"
        assert result.degraded and not result.evidence_ids


@pytest.mark.parametrize("stage", ["tool", "model", "service"])
def test_terminal_failure_preserves_only_diagnostic_identifier(stage):
    failure = ContractError(
        code="TIMEOUT",
        safe_message="SENTINEL",
        trace_id="root",
        stage=stage,
        retryable=False,
    )
    requests = []

    async def fail(messages: tuple[Message, ...]) -> ContractError:
        requests.append(messages)
        return failure

    result = asyncio.run(
        assess_evidence(
            "价格？",
            (item("a", "苹果五元"),) if stage == "model" else failure,
            assessor=LLMAssessor(fail),
        )
    )
    assert bool(requests) == (stage == "model")
    assert result.status == "error" and result.diagnostic_id == "root"
    assert not result.degraded
    assert not result.evidence_ids and not result.missing_aspects
    assert "SENTINEL" not in result.model_dump_json()


def test_only_absent_constraints_are_proposed_for_a_followup():
    model = Model()
    result = asyncio.run(
        assess_evidence(
            "2025年《报价单》里的“苹果”价格？",
            (item("a", "2025年蓝莓五元"),),
            assessor=LLMAssessor(model.generate),
        )
    )
    assert not model.requests
    assert result.status == "insufficient"
    assert result.missing_aspects == ("苹果",)
    assert result.suggested_query == "苹果"


def test_conflict_does_not_erase_another_missing_object():
    model = Model(
        json.dumps(
            {
                "sufficient": False,
                "missing_aspects": [],
                "suggested_query": None,
                "evidence_ids": [],
                "conflicting_ids": ["a", "b"],
            }
        )
    )
    result = asyncio.run(
        assess_evidence(
            "“苹果”和“蓝莓”各多少钱？",
            (item("a", "苹果五元"), item("b", "苹果六元")),
            assessor=LLMAssessor(model.generate),
        )
    )
    assert result.status == "conflicting"
    assert result.missing_aspects == ("蓝莓",)
    assert result.suggested_query is None


def test_explicit_year_includes_dates_inside_that_year():
    model = Model(judgment("a"))
    result = asyncio.run(
        assess_evidence(
            "2025年苹果价格？",
            (item("a", "2025-01-01 苹果五元"),),
            assessor=LLMAssessor(model.generate),
        )
    )
    assert result.status == "complete"
    assert result.evidence_ids == ("a",)


def test_degradation_keeps_gaps_even_when_other_dates_cover_the_missing_object():
    model = Model("{")
    result = asyncio.run(
        assess_evidence(
            "2025年“苹果”和“蓝莓”各多少钱？",
            (item("a", "2025年苹果五元"), item("b", "2024年蓝莓六元")),
            assessor=LLMAssessor(model.generate),
        )
    )
    assert result.degraded and result.status == "insufficient"
    assert result.missing_aspects == ("蓝莓",)
    assert result.suggested_query == "蓝莓"


def test_price_immediately_after_year_does_not_hide_the_date():
    model = Model(judgment("a"))
    result = asyncio.run(
        assess_evidence(
            "2025年“苹果”多少钱？",
            (item("a", "苹果2025年5元"),),
            assessor=LLMAssessor(model.generate),
        )
    )
    assert result.status == "complete"
    assert result.evidence_ids == ("a",)


@pytest.mark.parametrize(
    "evidence",
    [
        (item("a", "2026年苹果五元"), item("b", "2025年蓝莓六元")),
        (item("a", "2026年苹果五元。2025年蓝莓六元。"),),
    ],
)
def test_wrong_year_for_each_explicitly_dated_object_rules_out_both_hits(evidence):
    model = Model(judgment(*(e.evidence_id for e in evidence)))
    result = asyncio.run(
        assess_evidence(
            "2025年“苹果”和2026年“蓝莓”各多少钱？",
            evidence,
            assessor=LLMAssessor(model.generate),
        )
    )
    assert not model.requests
    assert result.status == "insufficient"
    assert result.missing_aspects == ("2025年“苹果”", "2026年“蓝莓”")
