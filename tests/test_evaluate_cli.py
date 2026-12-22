import json
from hashlib import sha256
from pathlib import Path

import pytest
import yaml

from tests.test_search import EXAMPLES
from tests.test_search import cli as cli

HIT = "custom.context.evidence.hit_rate"
ARGS = ("evaluate", "--dataset", "cases.jsonl", "--manifest", "aliases.json")


def write_cases(rows):
    Path("cases.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


@pytest.fixture
def experiment(cli):
    path = Path("config.yaml")
    data = yaml.safe_load(path.read_text())
    module = yaml.safe_load((EXAMPLES / "rerank.yaml").read_text())
    for key in ("active", "providers", "models"):
        data[key].update(module[key])
    data["retrieval"] = {
        "fusion": {"top_k": 2},
        "reranker": {"enabled": False, "top_k": 1},
        "context": {"top_k": 1, "max_tokens": 5},
    }
    path.write_text(yaml.safe_dump(data))
    Path("input").mkdir()
    for name in ("alpha", "bravo"):
        Path(f"input/{name}.txt").write_text(name)
    cli("ingest", "input")
    Path("aliases.json").write_text(
        json.dumps(
            {
                "a": {
                    "relative_path": "alpha.txt",
                    "normalized_sha256": sha256(b"alpha").hexdigest(),
                }
            }
        )
    )
    rows = [
        {
            "id": key,
            "query": query,
            "answerable": True,
            "evidence": [{"document_version_id": "a", "start_char": 0, "end_char": 5}],
        }
        for key, query in (
            ("better", "bravo"),
            ("same", "same"),
            ("worse", "alpha"),
            ("broken", "fail"),
        )
    ]
    rows[1]["user_filters"] = {"source_key": "alpha.txt"}
    write_cases(rows)
    return data["retrieval"], rows


def test_batch_scores_only_retained_hits_and_visible_evidence(cli, experiment):
    retrieval, _ = experiment
    retrieval["context"]["max_tokens"] = 3
    configure(retrieval)
    report = cli(*ARGS)
    assert report["cutoffs"] == {"dense": 30, "bm25": 30, "fusion": 2, "context": 1}
    assert report["max_tokens"] == 3
    assert report["evidence_threshold"] == 1
    assert report["dataset_hash"] and report["snapshot_id"]
    assert report["config_fingerprint"] and report["components"]["embedding"]
    assert report["metric_version"]
    case = report["cases"]["worse"]
    assert case["status"] == "success"
    assert case["truncated"] and case["tokens_used"] == 3
    assert set(case["stages"]) == {"dense", "bm25", "fusion", "context"}
    metrics = report["metrics"]
    assert metrics["custom.fusion.evidence.hit_rate"]["case_values"]["worse"] == 1
    assert metrics[HIT]["case_values"]["worse"] == 0
    assert (
        metrics["custom.context.evidence.evidence_coverage"]["case_values"]["worse"]
        == 0.6
    )
    trace = cli("trace", "show", case["trace_id"])
    assert trace["events"][0]["parent_run_id"] == report["run_id"]
    assert trace["events"][0]["snapshot_id"] == report["snapshot_id"]


BASELINE = ("--baseline", "base.json")
VARIABLE = ("--variable", "retrieval.reranker.enabled")


def configure(retrieval):
    path = Path("config.yaml")
    data = yaml.safe_load(path.read_text())
    data["retrieval"] = retrieval
    path.write_text(yaml.safe_dump(data))


def baseline(cli):
    first = cli(*ARGS, "--variant-id", "control")
    Path("base.json").write_text(json.dumps(first))
    return first


def test_ac14_compare_common_samples_and_replay_the_regression(
    cli, experiment, stub_cross_encoder
):
    retrieval, _ = experiment
    first = baseline(cli)
    retrieval["reranker"]["enabled"] = True
    configure(retrieval)

    def score(query, batch):
        if query == "fail":
            raise RuntimeError("storage-sentinel")
        return [float(text != query) for text in batch]

    stub_cross_encoder(score)
    second = cli(*ARGS, *BASELINE, *VARIABLE, "--variant-id", "trial")
    diff = second["comparison"]
    assert diff["changed"] == [VARIABLE[1]]
    assert diff["incompatible"] == []
    assert diff["baseline_total"] == diff["current_total"] == 4
    assert diff["new_failures"] == ["broken"]
    assert second["cases"]["broken"]["reason"] == "RERANK_FAILED"
    assert diff["baseline_variant_id"] == "control" and second["variant_id"] == "trial"
    metric = diff["metrics"][HIT]
    assert (metric["baseline_valid"], metric["current_valid"], metric["common"]) == (
        4,
        3,
        3,
    )
    assert metric["baseline_only"] == ["broken"] and not metric["current_only"]
    assert metric["baseline"] == metric["current"] == pytest.approx(2 / 3)
    assert metric["delta"] == 0 and metric["unit"] == "pp"
    assert [
        (row["case_id"], row["change"], row["delta"]) for row in metric["cases"]
    ] == [
        ("worse", "regression", -100),
        ("better", "improvement", 100),
        ("same", "unchanged", 0),
    ]
    miss = diff["metrics"]["custom.context.evidence.miss_rate"]["cases"][0]
    assert (miss["case_id"], miss["change"], miss["delta"]) == (
        "worse",
        "regression",
        100,
    )
    latency = diff["metrics"]["custom.request.latency_p99_ms"]
    assert latency["unit"] == "ms"
    assert latency["delta"] == pytest.approx(latency["current"] - latency["baseline"])
    assert latency["baseline"] == max(row["baseline"] for row in latency["cases"])
    assert latency["current"] == max(row["current"] for row in latency["cases"])
    worse = metric["cases"][0]
    assert worse["baseline_trace_id"] == first["cases"]["worse"]["trace_id"]
    assert worse["trace_id"] == second["cases"]["worse"]["trace_id"]
    chunk = first["cases"]["worse"]["stages"]["context"]["hits"][0]["chunks"][0][
        "chunk_id"
    ]
    a, b = [
        cli("trace", "show", key, "--chunk-id", chunk)
        for key in (worse["baseline_trace_id"], worse["trace_id"])
    ]
    assert a["first_drop"] is None
    (visible,) = a["stages"]["context"]["reference"]["source_ranges"]
    assert (visible["start"], visible["end"]) == (0, 5)
    assert b["first_drop"] == "rerank" and b["stages"]["fusion"]["rank"] == 1
    rank = b["stages"]["rerank"]
    assert (rank["rank"], rank["top_k"], rank["reason"]) == (2, 1, "top_k")
    assert b["stages"]["context"]["reference"] is None
    scores = second["metrics"]
    assert [
        scores[f"custom.{stage}.evidence.hit_rate"]["case_values"]["worse"]
        for stage in ("fusion", "rerank", "context")
    ] == [1, 0, 0]


def test_mixed_rows_compare_only_matching_requests_and_resolved_annotations(
    cli, experiment
):
    _, rows = experiment
    baseline(cli)
    rows[0]["evidence"][0]["end_char"] = 4
    rows[1]["query"] = "query-sentinel"
    rows[3]["reviewed"] = False
    write_cases(
        [
            *rows,
            dict(rows[2], id="extra"),
            {"id": "invalid", "storage-sentinel": "private", "query": "x"},
        ]
    )
    current = cli(*ARGS, *BASELINE)
    comparison = current["comparison"]
    assert comparison["changed"] == ["dataset_hash"]
    assert comparison["excluded"] == {"better": ["annotation"], "same": ["request"]}
    assert comparison["baseline_only"] == ["broken"] and comparison["current_only"] == [
        "extra"
    ]
    assert comparison["current_total"] == 6
    assert [
        (issue["line"], issue["status"], issue["reason"]) for issue in current["issues"]
    ] == [
        (4, "pending", "needs_review"),
        (6, "invalid", "answerable: missing"),
        (6, "invalid", "invalid_fields"),
    ]
    diff = comparison["metrics"][HIT]
    assert (diff["common"], diff["baseline_valid"], diff["current_valid"]) == (1, 4, 4)
    assert diff["cases"][0]["case_id"] == "worse"


def test_snapshot_changes_and_undeclared_budgets_prevent_deltas(cli, experiment):
    retrieval, _ = experiment
    first = baseline(cli)
    Path("input/other.txt").write_text("other")
    cli("ingest", "input")
    retrieval["context"]["max_tokens"] = 3
    configure(retrieval)
    current = cli(*ARGS, *BASELINE, *VARIABLE)
    assert first["snapshot_id"] != current["snapshot_id"]
    assert (
        current["build_fingerprint"]
        and current["space_id"]
        and current["sparse_fingerprint"]
    )
    diff = current["comparison"]
    assert set(diff["incompatible"]) == {"snapshot_id", "retrieval.context.max_tokens"}
    assert diff["metrics"][HIT]["delta"] is None and diff["metrics"][HIT]["common"] == 0
    assert not diff["metrics"][HIT]["cases"]


def test_retry_keeps_distinct_traces_and_only_final_sample(
    cli, experiment, stub_cross_encoder
):
    retrieval, rows = experiment
    retrieval["reranker"]["enabled"] = True
    configure(retrieval)
    write_cases(rows[:1])
    first = True

    def once(query, batch):
        nonlocal first
        if first:
            first = False
            raise TimeoutError
        return [float(t != query) for t in batch]

    stub_cross_encoder(once)
    report = cli(*ARGS, "--retry")
    case = report["cases"]["better"]
    a, b = case["attempts"]
    assert a["trace_id"] != b["trace_id"] == case["trace_id"]
    assert a["reason"] == "TIMEOUT" and case["status"] == "success"
    for index, row in enumerate([a, b], 1):
        event = cli("trace", "show", row["trace_id"])["events"][0]
        assert event["attempt"] == index and event["variant_id"] == report["variant_id"]
    assert report["metrics"][HIT]["n_valid"] == report["total"] == 1
    assert report["metrics"]["custom.request.timeout"]["value"] == 0


def test_all_timeouts_leave_no_common_quality_or_latency_samples(
    cli, experiment, stub_cross_encoder
):
    retrieval, rows = experiment
    write_cases(rows[:1])
    baseline(cli)
    retrieval["reranker"]["enabled"] = True
    configure(retrieval)

    def timeout(*args):
        raise TimeoutError

    stub_cross_encoder(timeout)
    current = cli(*ARGS, *BASELINE, *VARIABLE)
    assert current["metrics"]["custom.request.timeout"]["value"] == 1
    comparison = current["comparison"]
    for key in (HIT, "custom.request.latency_p99_ms"):
        metric = comparison["metrics"][key]
        assert metric["common"] == 0 and metric["delta"] is None
        assert metric["baseline_only"] == ["better"]
        assert metric["current_reason"] in ("no_latency_samples", "not_evaluated")


def test_rejects_untrusted_baseline_and_inputs_without_echoing_their_contents(
    cli, experiment
):
    retrieval, rows = experiment
    write_cases(rows[:1])
    good = baseline(cli)
    assert cli(*ARGS, *BASELINE, "--variable", "storage-sentinel", status=2)["error"]
    current = cli(*ARGS, *BASELINE)
    Path("base.json").write_text(json.dumps(current))
    assert cli(*ARGS, *BASELINE)["comparison"]["metrics"][HIT]["common"] == 1
    good["cases"]["better"]["trace_id"] = "storage-sentinel"
    Path("base.json").write_text(json.dumps(good))
    assert cli(*ARGS, *BASELINE, status=2)["error"] == "invalid baseline"
    Path("base.json").write_text("storage-sentinel")
    assert cli(*ARGS, *BASELINE, status=2)["error"] == "invalid baseline"
    Path("aliases.json").write_text("storage-sentinel")
    assert cli(*ARGS, status=2)["error"] == "invalid evaluation input"
    retrieval["allowed_collections"] = ["other"]
    configure(retrieval)
    assert cli(*ARGS, status=1)["code"] == "ACCESS_DENIED"


def test_strict_degradation_and_missing_labels_explain_quality_exclusions(
    cli, experiment, stub_cross_encoder
):
    retrieval, rows = experiment
    retrieval["reranker"].update(enabled=True, on_error="fallback")
    configure(retrieval)
    write_cases(
        [rows[2], rows[3], {"id": "none", "query": "unknown", "answerable": False}]
    )

    def score(query, batch):
        if query == "fail":
            raise RuntimeError("storage-sentinel")
        return [1.0 for _ in batch]

    stub_cross_encoder(score)
    report = cli(*ARGS)
    assert report["cases"]["broken"]["status"] == "degraded"
    assert report["cases"]["broken"]["reason"] == "RERANK_FAILED"
    assert report["quality_exclusions"] == {
        "broken": "strict_routes",
        "none": "unanswerable",
    }
    assert report["metrics"][HIT]["n_valid"] == 1
    assert report["metrics"]["custom.request.latency_p99_ms"]["n_valid"] == 3


def test_baseline_cannot_reintroduce_failed_scores_or_hide_budget_edits(
    cli, experiment
):
    _, rows = experiment
    write_cases(rows[:1])
    report = baseline(cli)
    row = report["cases"]["better"]
    row["status"] = "error"
    Path("base.json").write_text(json.dumps(report))
    assert cli(*ARGS, *BASELINE, status=2)["error"] == "invalid baseline"
    row["status"] = "success"
    report["max_tokens"] = 1000
    Path("base.json").write_text(json.dumps(report))
    assert cli(*ARGS, *BASELINE, status=2)["error"] == "invalid baseline"


def test_shared_paths_resolve_by_version_or_unique_fingerprint_per_case(
    cli, experiment
):
    _, rows = experiment
    version = cli("search", "alpha")["context"][0]["document_version_id"]
    Path("other").mkdir()
    Path("other/alpha.txt").write_text("different")
    cli("ingest", "other")
    direct = dict(
        rows[0],
        id="direct",
        evidence=[dict(rows[0]["evidence"][0], document_version_id=version)],
    )
    write_cases([direct])
    assert set(cli(*ARGS[:3])["cases"]) == {"direct"}
    write_cases([direct, rows[0]])
    assert set(cli(*ARGS)["cases"]) == {"direct", "better"}
    Path("another").mkdir()
    Path("another/alpha.txt").write_text("alpha")
    cli("ingest", "another")
    report = cli(*ARGS)
    assert set(report["cases"]) == {"direct"}
    assert [(i["case_id"], i["reason"]) for i in report["issues"]] == [
        ("better", "ambiguous_version")
    ]


def test_batch_counts_invalid_lines_once_and_compares_safe_diagnostics(cli, experiment):
    _, rows = experiment
    write_cases(
        [
            dict(rows[0], reviewed=False),
            {"id": "bad", "answerable": "no", "storage-sentinel": True},
        ]
    )
    first = baseline(cli)
    assert first["total"] == 2
    assert first["metrics"]["custom.request.invalid"]["value"] == 1
    assert [i["reason"] for i in first["issues"]] == [
        "needs_review",
        "query: missing",
        "answerable: bool_type",
        "invalid_fields",
    ]
    write_cases([rows[0], {"id": "new"}])
    current = cli(*ARGS, *BASELINE)
    diff = current["comparison"]
    assert diff["current_only"] == ["better"]
    assert diff["baseline_issues"] == first["issues"]
    assert diff["current_issues"] == current["issues"]
    first["issues"][0]["reason"] = "storage-sentinel"
    Path("base.json").write_text(json.dumps(first))
    assert cli(*ARGS, *BASELINE, status=2)["error"] == "invalid baseline"


def test_baseline_stage_cutoffs_must_match_the_recorded_route_settings(cli, experiment):
    _, rows = experiment
    write_cases(rows[:1])
    first = baseline(cli)
    for stage in ("dense", "bm25", "fusion", "context", "rerank"):
        tampered = dict(first, cutoffs=first["cutoffs"] | {stage: 100})
        Path("base.json").write_text(json.dumps(tampered))
        assert cli(*ARGS, *BASELINE, status=2)["error"] == "invalid baseline"


def test_undeclared_component_and_build_changes_block_comparisons(cli, experiment):
    _, rows = experiment
    write_cases(rows[:1])
    report = baseline(cli)
    report["components"]["embedding"] = "a" * 64
    fields = (
        "space_id",
        "sparse_fingerprint",
        "build_fingerprint",
        "config_fingerprint",
    )
    report.update(dict.fromkeys(fields, "b" * 64))
    Path("base.json").write_text(json.dumps(report))
    diff = cli(*ARGS, *BASELINE, *VARIABLE)["comparison"]
    assert set(diff["incompatible"]) == {"components.embedding", *fields}
    assert diff["metrics"][HIT]["common"] == 0
    assert diff["metrics"][HIT]["delta"] is None
