import asyncio
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from mcp_knowledge_hub.application.dataset import load_dataset
from mcp_knowledge_hub.bootstrap.evaluation import evaluate
from mcp_knowledge_hub.bootstrap.schema import Evaluation, Evaluator
from mcp_knowledge_hub.bootstrap.sources import ConfigError
from mcp_knowledge_hub.contracts.dataset import Annotation, ChunkTarget, Evidence
from mcp_knowledge_hub.contracts.documents import SourceRange
from mcp_knowledge_hub.contracts.evaluation import (
    BaseEvaluator,
    EvaluationBatch,
    EvaluationSample,
    LatencyConditions,
    MetricResult,
    RankedHit,
    StageResult,
)
from mcp_knowledge_hub.plugins.evaluation import CustomEvaluator
from mcp_knowledge_hub.plugins.loaders import Loader

EXAMPLES = Path("examples")


def hit(start, end, version="v"):
    return RankedHit(
        document_version_id=version,
        source_ranges=(SourceRange(start=start, end=end, block_id="block"),),
    )


def test_ac13_scoring_and_isolation(tmp_path: Path):
    loader = Loader(collection_id="demo", source_root=EXAMPLES / "corpus")
    versions = {name: loader.load(name)[1] for name in ("guide.md", "ops.md")}
    manifest = json.loads((EXAMPLES / "manifest.json").read_text())
    manifest["old"] = {"relative_path": "guide.md", "normalized_sha256": "0" * 64}
    aliases = tmp_path / "manifest.json"
    aliases.write_text(json.dumps(manifest))
    rows = [
        json.loads(line) for line in (EXAMPLES / "cases.jsonl").read_text().splitlines()
    ]
    rows[0].update(reference_answer="SENTINEL", manual_filters={"source_id": "PRIVATE"})
    duplicate = dict(rows[0], id="duplicate")
    stale = dict(rows[3], id="stale", answerable=True, relevant_documents=["old"])
    path = tmp_path / "cases.jsonl"
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in [*rows, duplicate, duplicate, stale])
    )
    dataset = load_dataset(path, versions=versions, manifest=aliases)
    assert [(i.line, i.reason) for i in dataset.issues] == [
        (5, "duplicate_id"),
        (6, "duplicate_id"),
        (7, "fingerprint_mismatch"),
    ]
    predictions = {
        row["case_id"]: StageResult(
            hits=tuple(
                hit(
                    entry["start_char"],
                    entry["end_char"],
                    dataset.aliases[entry["document_version_id"]],
                )
                for entry in row["results"]
            )
        )
        for row in map(
            json.loads, (EXAMPLES / "predictions.jsonl").read_text().splitlines()
        )
    }
    requests = []

    def retrieve(*args, **kwargs):
        requests.append((args, kwargs))
        return predictions[next(row["id"] for row in rows if row["query"] == args[0])]

    batch = EvaluationBatch(
        dataset_hash=dataset.dataset_hash,
        snapshot_id="demo",
        issues=dataset.issues,
        samples=tuple(
            EvaluationSample(
                case_id=case.id,
                query=case.query,
                annotation=case.annotation,
                stages={"context": case.retrieve(retrieve, "demo")},
            )
            for case in dataset.cases
        ),
    )
    assert requests == [
        ((row["query"], "demo"), {"filters": {}, "top_k": None, "max_tokens": None})
        for row in rows
    ]
    evaluator: BaseEvaluator = CustomEvaluator()
    scores = asyncio.run(evaluator.evaluate(batch))
    expected = json.loads((EXAMPLES / "expected.json").read_text())
    assert scores["custom.request.total"].value == 7
    assert scores["custom.request.stale"].value == 1
    assert scores["custom.request.invalid"].value == 2
    assert scores["custom.request.stale"].n_valid == 7
    prefix = "custom.context.evidence."
    recall = scores[prefix + "recall"]
    assert recall.evidence_threshold == expected.pop("strict_threshold")
    for case in dataset.cases:
        label = next(
            (
                name
                for name in ("full", "partial", "miss")
                if scores[
                    prefix + ("miss_rate" if name == "miss" else name + "_hit_rate")
                ].case_values.get(case.id)
            ),
            "unanswerable",
        )
        assert label == expected.pop(case.id)
    n_valid = expected.pop("n_valid")
    for key, value in expected.items():
        metric = scores[prefix + key]
        assert metric.value == pytest.approx(value)
        assert metric.n_valid == n_valid
        assert set(metric.case_values) == {"q01", "q02", "q03"}
        assert metric.status == "success"
        assert metric.unit == "ratio"
        assert metric.higher_is_better == (key != "miss_rate")
        assert metric.stage == "context"


def score(*samples, **options):
    batch = EvaluationBatch(
        dataset_hash="data", snapshot_id="snapshot", samples=samples
    )
    return asyncio.run(CustomEvaluator(**options).evaluate(batch))


def test_only_visible_ranges_of_the_right_version_count_at_each_stage():
    target = Evidence(document_version_id="v", start_char=10, end_char=20)
    chunk = ChunkTarget(chunk_id="c", chunk_set_id="active")
    first = RankedHit(
        document_version_id="v",
        source_ranges=(
            SourceRange(start=1, end=13, block_id="left"),
            SourceRange(start=18, end=25, block_id="right"),
        ),
        chunks=(chunk.model_copy(update={"chunk_set_id": "old"}),),
    )
    last = RankedHit(
        document_version_id="v",
        source_ranges=(SourceRange(start=13, end=18, block_id="middle"),),
        chunks=(chunk,),
    )
    sample = EvaluationSample(
        case_id="q",
        query="q",
        annotation=Annotation(
            answerable=True,
            evidence=(target,),
            relevant_documents=("v",),
            relevant_chunks=(chunk,),
        ),
        stages={
            "dense": StageResult(hits=(hit(10, 20, "old"),)),
            "bm25": StageResult(hits=(first, first)),
            "fusion": StageResult(hits=(first, first, last)),
            "rerank": StageResult(hits=(last, first)),
            "context": StageResult(hits=(hit(13, 16),)),
        },
    )
    results = score(sample)
    assert results["custom.dense.evidence.evidence_coverage"].value == 0
    assert results["custom.bm25.evidence.evidence_coverage"].value == 0.5
    assert results["custom.bm25.document.recall"].value == 1
    assert results["custom.bm25.chunk.recall"].value == 0
    assert results["custom.fusion.chunk.mrr"].value == pytest.approx(1 / 3)
    assert results["custom.fusion.evidence.mrr"].value == pytest.approx(1 / 3)
    assert results["custom.rerank.evidence.mrr"].value == 0.5
    assert results["custom.context.evidence.evidence_coverage"].value == 0.3
    assert results["custom.context.evidence.recall"].value == 0
    relaxed = score(sample, evidence_threshold=0.5)
    assert relaxed["custom.bm25.evidence.recall"].value == 1
    assert relaxed["custom.bm25.evidence.recall"].evidence_threshold == 0.5
    assert relaxed["custom.fusion.evidence.mrr"].value == 1
    overlap = score(sample, evidence_threshold=0)
    assert overlap["custom.dense.evidence.recall"].value == 0
    assert overlap["custom.context.evidence.recall"].value == 1


def test_skipped_references_and_absent_stages_are_not_retrieval_misses():
    sample = EvaluationSample(
        case_id="q",
        query="q",
        annotation=Annotation(answerable=True, relevant_documents=("v",)),
        stages={"dense": StageResult(hits=())},
    )
    scores = score(sample)
    assert not any(result.stage == "rerank" for result in scores.values())
    assert scores["custom.dense.document.miss_rate"].value == 1
    assert scores["custom.dense.document.mrr"].value == 0
    for name in (
        "chunk.recall",
        "evidence.mrr",
        "candidate.precision",
        "candidate.ndcg",
    ):
        metric = scores[f"custom.dense.{name}"]
        assert (metric.status, metric.value, metric.n_valid) == ("skipped", None, 0)
        assert metric.reason
    assert scores["custom.answer.abstention_rate"].reason == "no_answer_decision"


def test_precision_requires_comparable_candidate_labels_and_ndcg_requires_grades(
    tmp_path,
):
    from mcp_knowledge_hub.contracts.documents import Chunk, ChunkSet

    version = Loader(collection_id="demo", source_root=EXAMPLES / "corpus").load(
        "guide.md"
    )[1]
    ranges = (SourceRange(start=0, end=1, block_id=version.blocks[0].block_id),)
    chunks = tuple(
        Chunk(
            id=name,
            chunk_set_id="active",
            document_version_id=version.id,
            source_ranges=ranges,
            original_text=version.normalized_text[:1],
            retrieval_text="x",
        )
        for name in "abc"
    )
    group = ChunkSet(
        id="active",
        document_version_id=version.id,
        chunks=chunks,
        splitter_fingerprint="fixed",
    )
    path = tmp_path / "cases.jsonl"
    rows = [
        dict(
            id=key,
            query="q",
            answerable=True,
            relevant_documents=[version.id],
            candidate_labels=[
                dict(chunk_set_id="active", chunk_id=name, relevance=grade)
                for name, grade in zip("abc", grades, strict=True)
            ],
        )
        for key, grades in [("binary", [False, True, True]), ("graded", [0, 1, 2])]
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    dataset = load_dataset(path, versions={"guide.md": version}, chunk_sets=[group])
    assert not dataset.issues
    ranks = tuple(
        RankedHit(
            document_version_id=version.id,
            source_ranges=ranges,
            chunks=(ChunkTarget(chunk_id=name, chunk_set_id="active"),),
        )
        for name in "ab"
    )
    scores = score(
        *(
            EvaluationSample(
                case_id=case.id,
                query=case.query,
                annotation=case.annotation,
                stages={
                    "fusion": StageResult(hits=ranks),
                    "context": StageResult(hits=(hit(0, 1),)),
                },
            )
            for case in dataset.cases
        )
    )
    assert scores["custom.fusion.candidate.precision"].case_values == {
        "binary": 0.5,
        "graded": 0.5,
    }
    assert scores["custom.fusion.candidate.ndcg"].case_values == {
        "graded": pytest.approx(0.17376534287144002)
    }
    assert scores["custom.context.candidate.precision"].value is None


def test_execution_failures_and_unanswerable_cases_have_separate_denominators():
    samples = [
        EvaluationSample(
            case_id=status,
            query="q",
            status=status,
            annotation=Annotation(answerable=True, relevant_documents=("v",)),
            stages={
                "context": StageResult(hits=() if status == "success" else (hit(0, 1),))
            },
        )
        for status in ("success", "degraded", "error", "skipped", "timeout")
    ]
    for i, decision in enumerate(("abstain", "abstain", "answered", None)):
        samples.append(
            EvaluationSample(
                case_id=f"negative-{i}",
                query="q",
                annotation=Annotation(answerable=False),
                stages={},
                answer_decision=decision,
            )
        )
    metrics = score(*samples)
    for name in ("degraded", "error", "skipped", "timeout"):
        metric = metrics[f"custom.request.{name}"]
        assert (metric.value, metric.n_valid, metric.unit) == (1, 9, "count")
        assert not metric.higher_is_better
    assert metrics["custom.context.document.recall"].case_values == {"success": 0}
    relaxed = score(*samples, strict_routes=False)
    assert relaxed["custom.context.document.recall"].case_values == {
        "success": 0,
        "degraded": 1,
    }
    abstain = metrics["custom.answer.abstention_rate"]
    assert (abstain.value, abstain.n_valid) == (pytest.approx(2 / 3), 3)
    wrong = metrics["custom.answer.wrong_answer_rate"]
    assert (wrong.value, wrong.n_valid, wrong.higher_is_better) == (
        pytest.approx(1 / 3),
        3,
        False,
    )
    excluded = score(*samples[1:5])["custom.context.document.recall"]
    assert (excluded.status, excluded.reason, excluded.value) == (
        "skipped",
        "no_valid_samples",
        None,
    )


def test_p99_is_nearest_rank_on_completed_requests_with_conditions():
    conditions = LatencyConditions(cache="disabled", warmup=3, concurrency=2)
    batch = EvaluationBatch(
        dataset_hash="data",
        snapshot_id="snapshot",
        conditions=conditions,
        samples=tuple(
            EvaluationSample(
                case_id=str(ms),
                query="q",
                annotation=Annotation(answerable=False),
                stages={},
                status="error" if ms == 103 else "timeout" if ms == 102 else "success",
                latency_ms=ms,
            )
            for ms in range(103, 0, -1)
        ),
    )
    results = asyncio.run(CustomEvaluator().evaluate(batch))
    latency = results["custom.request.latency_p99_ms"]
    assert (latency.n_valid, latency.value, latency.unit) == (101, 100, "ms")
    assert latency.stage == "request" and not latency.higher_is_better
    assert latency.conditions == conditions
    assert latency.case_values["101"] == 101
    assert (
        results["custom.request.error"].value
        == results["custom.request.timeout"].value
        == 1
    )
    assert score()["custom.request.latency_p99_ms"].reason == "no_latency_samples"


class Extension:
    def __init__(self, key):
        self.key = key

    def required_fields(self) -> set[str]:
        return {"answer", "annotation.reference_answer"}

    def supported_stages(self) -> set[str]:
        return {"answer"}

    async def evaluate(self, batch: EvaluationBatch) -> dict[str, MetricResult]:
        sample = batch.samples[0]
        with pytest.raises(ValidationError):
            sample.annotation.reference_answer = "changed"
        with pytest.raises(TypeError):
            dict.update(sample.stages, {"context": StageResult(hits=())})
        return {
            self.key: MetricResult(
                stage="answer",
                status="success",
                n_valid=1,
                value=float(sample.answer == sample.annotation.reference_answer),
                case_values={sample.case_id: 1},
            )
        }


@pytest.fixture
def evaluator_batch():
    return EvaluationBatch(
        dataset_hash="data",
        snapshot_id="v",
        samples=(
            EvaluationSample(
                case_id="q",
                query="q",
                answer="expected",
                stages={"context": StageResult(hits=())},
                annotation=Annotation(
                    answerable=True,
                    reference_answer="expected",
                    relevant_documents=("v",),
                ),
            ),
        ),
    )


@pytest.mark.parametrize(
    ("adapter", "fields", "stages", "metric", "value"),
    [
        (
            CustomEvaluator(),
            {"case_id", "annotation", "stages"},
            {"dense", "bm25", "fusion", "rerank", "context", "request", "answer"},
            "custom.context.document.recall",
            0,
        ),
        (
            Extension("ragas.agreement"),
            {"answer", "annotation.reference_answer"},
            {"answer"},
            "ragas.agreement",
            1,
        ),
        (
            Extension("deepeval.agreement"),
            {"answer", "annotation.reference_answer"},
            {"answer"},
            "deepeval.agreement",
            1,
        ),
        (
            Extension("local.agreement"),
            {"answer", "annotation.reference_answer"},
            {"answer"},
            "local.agreement",
            1,
        ),
    ],
)
def test_evaluator_contract(
    adapter: BaseEvaluator, fields, stages, metric, value, evaluator_batch
):
    assert adapter.required_fields() == fields
    assert adapter.supported_stages() == stages
    scores = asyncio.run(adapter.evaluate(evaluator_batch))
    assert scores[metric].value == value
    assert scores[metric].case_values == {"q": value}
    assert all(result.stage in stages for result in scores.values())


def test_lazy_contract_extensions_read_the_same_immutable_results(evaluator_batch):
    batch = evaluator_batch
    enabled = ["custom", "ragas", "deepeval", "local"]
    config = Evaluation(
        evaluators=[
            Evaluator(provider=name, enabled=name in enabled)
            for name in [*enabled, "disabled", "missing"]
        ]
    )
    factories = {
        key: lambda key=key: Extension(key + ".agreement") for key in enabled[1:]
    }

    def disabled():
        raise AssertionError("disabled adapter initialized")

    results = asyncio.run(
        evaluate(batch, config, factories={**factories, "disabled": disabled})
    )
    for key in enabled[1:]:
        assert results[key + ".agreement"].value == 1
    assert results["custom.context.document.recall"].value == 0
    for invalid in ("agreement", "ragas.agreement"):
        with pytest.raises(ConfigError, match="metric"):
            asyncio.run(
                evaluate(
                    batch,
                    config,
                    factories={
                        **factories,
                        "local": lambda invalid=invalid: Extension(invalid),
                    },
                )
            )


def test_repeated_case_cannot_overwrite_a_measurement():
    sample = EvaluationSample(
        case_id="id", query="query", annotation=Annotation(answerable=False), stages={}
    )
    with pytest.raises(ValidationError, match="duplicate case_id"):
        score(sample, sample)


@pytest.mark.parametrize("value,reason", [(0.0, "missing"), (None, None)])
def test_skipped_plugin_metrics_must_explain_missing_scores(value, reason):
    with pytest.raises(ValidationError):
        MetricResult(
            stage="answer",
            status="skipped",
            n_valid=0,
            case_values={},
            value=value,
            reason=reason,
        )
