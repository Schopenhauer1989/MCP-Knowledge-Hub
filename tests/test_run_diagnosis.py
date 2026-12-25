import json
from pathlib import Path

import pytest

from tests.test_evaluate_cli import ARGS, write_cases
from tests.test_evaluate_cli import experiment as experiment
from tests.test_search import cli as cli


def test_report_retains_only_resolved_target_coordinates(cli, experiment):
    _, rows = experiment
    row = rows[0]
    row.update(
        query="query-sentinel", reference_answer="private-answer", tags=["private-tag"]
    )
    row["evidence"][0]["text"] = "alpha"
    write_cases([row])
    report = cli(*ARGS)
    case = report["cases"]["better"]
    [span] = case["targets"]["ranges"]
    assert span["document_id"]
    assert span["document_version_id"] in {
        h["document_version_id"] for h in case["stages"]["dense"]["hits"]
    }
    assert (span["start"], span["end"]) == (0, 5)
    assert not any(
        value in str(report) for value in ("alpha", "private-answer", "private-tag")
    )


def diagnose(cli, report, *args):
    Path("report.json").write_text(json.dumps(report))
    return cli("diagnose", "report.json", *args)


def test_ac32_distinct_failures_and_cross_chunk_coverage(
    cli, tmp_path, monkeypatch, stub_cross_encoder
):
    import yaml

    from mcp_knowledge_hub.bootstrap import Registry, resolve_config
    from tests.test_feedback_diagnosis import known_ranking
    from tests.test_hybrid import routes
    from tests.test_search import EXAMPLES

    path = Path("config.yaml")
    config = yaml.safe_load(path.read_text())
    module = yaml.safe_load((EXAMPLES / "rerank.yaml").read_text())
    for key in ("active", "providers", "models"):
        config[key].update(module[key])
    config["retrieval"] = dict(
        routes=routes(4),
        fusion={"top_k": 3},
        reranker={"enabled": True, "top_k": 2, "batch_size": 3},
        context={"max_tokens": 4},
    )
    config["ingestion"] = {"splitter": {"chunk_size": 5, "overlap": 2}}
    path.write_text(yaml.safe_dump(config))
    source = Path("guide.txt")
    source.write_text("abcdefghijklmn")
    with (
        Registry(resolve_config(path, environ={})) as registry,
        registry.workspace() as workspace,
    ):
        registry.ingest(workspace, source.resolve())
        snapshot = workspace.manifest.active_snapshot("default")
        assert snapshot
        [doc] = snapshot.members
        known_ranking(doc, monkeypatch, stub_cross_encoder)
    selections = {
        "multiple": [(10, 14), (0, 4)],
        "cross": [(0, 14)],
        "tail": [(6, 14)],
        "retained": [(6, 8)],
    }
    write_cases(
        [
            dict(
                id=key,
                query="absent",
                answerable=True,
                evidence=[
                    dict(
                        document_version_id=doc.chunk_set.document_version_id,
                        start_char=s,
                        end_char=e,
                    )
                    for s, e in spans
                ],
            )
            for key, spans in selections.items()
        ]
    )
    report = cli("evaluate", "--dataset", "cases.jsonl")
    assert report["metrics"]["custom.context.evidence.full_hit_rate"]["n_valid"] == 4
    summary = diagnose(cli, report)
    assert summary["n_valid"] == 4 and summary["incomplete"] == 3
    assert summary["counts"] == {"fusion": 1, "rerank": 1, "context": 1}
    cases = summary["cases"]
    assert cases["retained"]["full_hit"] and cases["retained"]["failure"] is None
    assert cases["tail"]["failure"] == "context"
    assert cases["cross"]["failure"] == "fusion"
    [span] = cases["cross"]["diagnosis"]["segments"]
    assert span["stages"]["dense"]["first_rank"] == 4
    assert span["stages"]["bm25"]["coverage"] == 0
    assert span["stages"]["fusion"]["coverage"] == 13 / 14
    assert span["stages"]["context"]["coverage"] == 4 / 14
    selected = diagnose(cli, report, "--stage", "rerank")
    assert selected["counts"] == summary["counts"] and selected["n_valid"] == 4
    assert list(selected["cases"]) == ["multiple"]
    case = selected["cases"]["multiple"]
    assert case["trace_id"] == report["cases"]["multiple"]["trace_id"]
    tail, head = case["diagnosis"]["segments"]
    assert tail["stages"]["context"]["checks"] == ["context_budget", "merged_ranges"]
    assert head["stages"]["rerank"]["checks"] == ["rerank_order"]


def test_personal_diagnosis_uses_evaluated_targets_and_final_trace(tmp_path):
    from tests.test_candidate_review import candidate, submit
    from tests.test_local_api import completed, listening
    from tests.test_stdio import configure, publish
    from tests.test_tuning_set import approve

    configure(tmp_path)
    publish(tmp_path, guide="hello private body")
    with listening(tmp_path) as api:
        positive = approve(api, candidate(api, query="private question"))
        key = positive["candidate_id"]
        approve(api, candidate(api, "no_answer"))
        pending = candidate(api)
        job = completed(
            api, api.post("tuning-set/evaluate", json={"collection": "demo"})
        )
        path = "evaluations/" + job["evaluation_id"]
        report = api.get(path).json()
        assert submit(
            api,
            positive,
            "edit",
            query="another",
            filters={},
            ranges=[dict(positive["ranges"][0], end=2)],
            answerable=True,
        ).is_success
        response = api.get(path + "/diagnosis", params={"case_id": key})
        assert response.is_success, response.text
        assert response.headers["cache-control"] == "no-store"
        summary = response.json()
        assert summary["dataset_hash"] == report["dataset_hash"]
        assert summary["run_id"] == report["run_id"]
        assert summary["n_valid"] == 1 and summary["total"] == 3
        assert summary["exclusions"] == {"pending": 1, "unanswerable": 1}
        assert summary["issues"][0]["case_id"] == pending["candidate_id"]
        assert list(summary["cases"]) == [key]
        detail = summary["cases"][key]["diagnosis"]
        assert detail["trace_id"] == report["cases"][key]["trace_id"]
        assert detail["trace_id"] != positive["sources"][0]["trace_id"]
        assert [s["target"] for s in detail["segments"]] == positive["ranges"]
        assert "private" not in response.text and "private" not in str(report)
        assert api.get(path + "/diagnosis?stage=unknown").status_code == 422
        configure(tmp_path, allowed=())
        assert api.get(path + "/diagnosis").status_code == 403


def test_legacy_report_requires_matching_dataset_and_annotation(cli, experiment):
    _, rows = experiment
    write_cases(rows[:1])
    report = cli(*ARGS)
    row = report["cases"]["better"]
    target = row.pop("targets")["ranges"][0]
    summary = diagnose(cli, report)
    assert summary["counts"] == {"insufficient": 1} and summary["n_valid"] == 1
    case = summary["cases"]["better"]
    assert case["target_status"] == "missing" and case["diagnosis"] is None
    match = diagnose(cli, report, *ARGS[1:])["cases"]["better"]
    assert match["target_status"] == "matched"
    assert match["diagnosis"]["segments"][0]["target"] == target
    assert match["failure"] == "context"
    fingerprint = row["annotation"]
    row["annotation"] = "0" * 64
    changed = diagnose(cli, report, *ARGS[1:])["cases"]["better"]
    assert changed["target_status"] == "mismatch" and changed["diagnosis"] is None
    row["annotation"] = fingerprint
    write_cases(rows[:2])
    changed = diagnose(cli, report, *ARGS[1:])["cases"]["better"]
    assert (
        changed["target_status"] == "mismatch" and changed["failure"] == "insufficient"
    )


def test_document_and_chunk_targets_have_no_invented_ranges(cli, experiment):
    _, rows = experiment
    report = cli(*ARGS)
    [hit] = report["cases"]["worse"]["stages"]["context"]["hits"]
    write_cases(
        [
            {k: v for k, v in row.items() if k != "evidence"} | labels
            for row, labels in zip(
                rows,
                [
                    {"relevant_documents": ["a"]},
                    {"relevant_chunks": hit["chunks"]},
                    {"relevant_documents": ["a"], "relevant_chunks": hit["chunks"]},
                    {
                        "relevant_documents": ["a"],
                        "user_filters": {"source_key": "absent"},
                    },
                ],
                strict=True,
            )
        ]
    )
    report = cli(*ARGS)
    summary = diagnose(cli, report)
    assert summary["n_valid"] == 4
    assert summary["counts"] == {"context": 1, "recall": 1}
    cases = summary["cases"]
    assert all(c["diagnosis"] is None for c in cases.values())
    assert cases["better"]["failure"] == "context"
    assert cases["better"]["documents"] == [hit["document_version_id"]]
    assert cases["same"]["chunks"] == hit["chunks"]
    assert cases["broken"]["failure"] == "recall"
    assert cases["broken"]["checks"] == ["filters", "recall_limit", "index"]
    assert cases["better"]["checks"] == ["context_budget", "merged_ranges"]
    assert cases["same"]["checks"] == []


def test_final_retry_and_exclusions_do_not_hide_missing_history(
    cli, experiment, stub_cross_encoder, tmp_path
):
    from datetime import UTC, datetime, timedelta

    from mcp_knowledge_hub.observability import TraceHistory
    from tests.test_evaluate_cli import configure

    retrieval, rows = experiment
    retrieval["reranker"].update(enabled=True)
    configure(retrieval)
    write_cases(
        [
            rows[0],
            rows[2],
            rows[3],
            {"id": "none", "query": "unknown", "answerable": False},
            {"id": "invalid"},
        ]
    )
    first = True

    def score(query, batch):
        nonlocal first
        if first:
            first = False
            raise TimeoutError
        if query == "fail":
            raise RuntimeError
        if query == "alpha":
            raise TimeoutError
        return [float(text == query) for text in batch]

    stub_cross_encoder(score)
    report = cli(*ARGS, "--retry")
    result = diagnose(cli, report)
    assert result["exclusions"] == {
        "invalid": 1,
        "error": 1,
        "timeout": 1,
        "unanswerable": 1,
    }
    retrieval["reranker"]["on_error"] = "fallback"
    configure(retrieval)
    strict = diagnose(cli, cli(*ARGS))
    assert strict["exclusions"] == {"invalid": 1, "strict_routes": 2, "unanswerable": 1}
    assert result["total"] == 5 and result["n_valid"] == 1
    [before, final] = report["cases"]["better"]["attempts"]
    case = result["cases"]["better"]
    assert case["attempts"] == [before, final]
    assert case["diagnosis"]["trace_id"] == final["trace_id"]
    assert case["failure"] == "rerank"
    TraceHistory(tmp_path / "data").cleanup(
        retention_days=1, now=datetime.now(UTC) + timedelta(days=2)
    )
    expired = diagnose(cli, report)["cases"]["better"]
    assert expired["diagnosis"]["status"] == "not_found"
    stages = expired["diagnosis"]["segments"][0]["stages"]
    assert (
        stages["fusion"]["status"] == "report_only"
        and stages["fusion"]["coverage"] == 1
    )
    assert stages["rerank"]["coverage"] == 0 and stages["rerank"]["checks"] == []
    assert expired["failure"] == "rerank"
    del report["cases"]["better"]["stages"]["fusion"]
    missing = diagnose(cli, report)["cases"]["better"]
    assert missing["failure"] == "insufficient"
    fusion = missing["diagnosis"]["segments"][0]["stages"]["fusion"]
    assert fusion["status"] == "missing_record" and fusion["coverage"] is None


def test_wrong_run_or_replaced_coordinates_cannot_supply_segment_diagnoses(
    cli, experiment
):
    _, rows = experiment
    write_cases(rows[:1])
    report = cli(*ARGS)
    case = report["cases"]["better"]
    case["targets"]["ranges"][0]["end"] = 2
    wrong = diagnose(cli, report)["cases"]["better"]
    assert wrong["target_status"] == "mismatch"
    assert wrong["failure"] == "insufficient" and wrong["diagnosis"] is None
    case.pop("targets")
    report["run_id"] = "0" * 32
    other = diagnose(cli, report, *ARGS[1:])["cases"]["better"]
    assert other["diagnosis"]["status"] == "mismatch"
    [span] = other["diagnosis"]["segments"]
    assert span["stages"]["context"]["status"] == "report_only"
    assert not span["stages"]["context"]["candidates"]


def test_legacy_showcase_rechecks_selected_language_and_tuning_split(cli):
    from mcp_knowledge_hub.bootstrap.showcase import stage_evaluation
    from mcp_knowledge_hub.interfaces.demo import Showcase

    workspace = Path("data")
    corpus, _ = Showcase("git", "en").stage(workspace)
    stage_evaluation(workspace, "git", "en")
    for source in (corpus / "en").glob("*.md"):
        if source.name not in ("git-for-each-ref.md", "git-rev-list.md"):
            source.unlink()
    cli("ingest", str(corpus), "--collection", "demo")
    args = ("--showcase", "tuning")
    report = cli("evaluate", *args)
    key = "history-08-en"
    expected = report["showcase"]["targets"][key]["evidence"]
    assert len(expected) == 2
    for row in report["cases"].values():
        row.pop("targets")
        row.pop("target_fingerprint")
    result = diagnose(cli, report, *args, "--case-id", key)
    assert (
        result["n_valid"]
        == report["metrics"]["custom.context.evidence.full_hit_rate"]["n_valid"]
    )
    assert result["n_valid"] + result["exclusions"]["stale"] == 20
    case = result["cases"][key]
    assert case["target_status"] == "matched"
    targets = [s["target"] for s in case["diagnosis"]["segments"]]
    assert [(t["document_version_id"], t["start"], t["end"]) for t in targets] == [
        (e["document_version_id"], e["start_char"], e["end_char"]) for e in expected
    ]
    mismatch = diagnose(cli, report, *args, "--source-lang", "ja", "--case-id", key)
    assert mismatch["cases"][key]["target_status"] == "mismatch"


def test_legacy_personal_questions_require_original_signed_export(tmp_path):
    from tests.test_candidate_review import candidate
    from tests.test_local_api import listening
    from tests.test_search_snapshot import cli
    from tests.test_stdio import configure, publish
    from tests.test_tuning_set import approve

    configure(tmp_path)
    publish(tmp_path, guide="hello private")
    with listening(tmp_path) as api:
        item = approve(api, candidate(api, query="private question"))
        body = {"collection": "demo"}
        url = "tuning-set/export"
        preview = api.post(url, json=body).json()
        body["confirm"] = preview["confirmation"]
        export = api.post(url, json=body).json()
    key = item["candidate_id"]
    report = cli(tmp_path, "evaluate", "--personal", "--collection", "demo")
    report["cases"][key].pop("targets")
    report["cases"][key].pop("target_fingerprint")
    (tmp_path / "report.json").write_text(json.dumps(report))
    path = tmp_path / "original.jsonl"
    path.write_text(export["dataset"])
    command = ("diagnose", "report.json", "--dataset", str(path))
    result = cli(tmp_path, *command)
    assert result["cases"][key]["target_status"] == "matched"
    assert "private" not in str(result)
    path.write_text(export["dataset"].replace("private question", "tampered"))
    mismatch = cli(tmp_path, *command)
    assert mismatch["cases"][key]["target_status"] == "mismatch"
    configure(tmp_path, allowed=())
    assert cli(tmp_path, *command, code=1) == {"code": "ACCESS_DENIED"}


def test_matching_trace_can_fill_gaps_but_conflicting_stage_does_not_explain_a_miss(
    cli, experiment
):
    _, rows = experiment
    write_cases(rows[:1])
    report = cli(*ARGS)
    row = report["cases"]["better"]
    del row["stages"]["fusion"]
    case = diagnose(cli, report)["cases"]["better"]
    assert case["failure"] == "context"
    assert case["diagnosis"]["segments"][0]["stages"]["fusion"]["coverage"] == 1
    row["stages"]["fusion"] = {"hits": []}
    conflict = diagnose(cli, report)["cases"]["better"]
    assert conflict["failure"] == "insufficient"
    assert conflict["diagnosis"]["status"] == "mismatch"


@pytest.mark.parametrize("missing", ["reference", "rank"])
def test_partial_history_cannot_supply_zero_coverage_for_missing_report_stages(
    cli, experiment, tmp_path, missing
):
    from datetime import UTC, datetime, timedelta

    from mcp_knowledge_hub.observability import TraceHistory

    _, rows = experiment
    write_cases(rows[:1])
    report = cli(*ARGS)
    row = report["cases"]["better"]
    history = TraceHistory(tmp_path / "data")
    [trace] = history.query(trace_id=row["trace_id"])
    history.cleanup(retention_days=1, now=datetime.now(UTC) + timedelta(days=2))
    for event in trace.events:
        if event.dense:
            event = event.model_copy(
                update={"dense": event.dense.model_copy(update={"hits": ()})}
            )
        if event.context:
            hits = tuple(
                hit.model_copy(update={missing: None}) for hit in event.context.hits
            )
            event = event.model_copy(
                update={"context": event.context.model_copy(update={"hits": hits})}
            )
        history(event)
    del row["stages"]["dense"], row["stages"]["context"]
    case = diagnose(cli, report)["cases"]["better"]
    assert case["failure"] == "insufficient"
    stages = case["diagnosis"]["segments"][0]["stages"]
    for name in ("dense", "context"):
        assert stages[name]["status"] == "missing_record"
        assert stages[name]["coverage"] is None
