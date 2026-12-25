import json
from hashlib import sha256
from pathlib import Path

from tests.test_diagnostics import invoke

FULL_HIT = "custom.context.evidence.full_hit_rate"


def open_demo(root: Path, lang: str):
    demo = invoke(root, "demo", "--lang", lang, XDG_DATA_HOME=str(root))
    entry = demo["evaluation"]
    rows = Path(entry["questions"]).read_text(encoding="utf-8").splitlines()
    return Path(demo["workspace"]), {r["id"]: r for r in map(json.loads, rows)}


def test_showcase_tuning_is_separate_from_acceptance(tmp_path, local_model):
    workspace, rows = open_demo(tmp_path, "en")
    for split, quota in (("tuning", 4), ("acceptance", 2)):
        report = invoke(workspace, "evaluate", "--showcase", split)
        expected = {
            key
            for key, row in rows.items()
            if f"split:{split}" in row["tags"] and "lang:en" in row["tags"]
        }
        assert report["total"] == 5 * quota
        assert not report["issues"]
        assert set(report["cases"]) == expected
        assert report["metrics"][FULL_HIT]["n_valid"] == 4 * quota
        view = report["showcase"]
        assert view["dataset"] == "git" and view["split"] == split
        assert view["mode"] == "mono"
        assert len(view["groups"]) == 5
        for group in view["groups"]:
            assert group["source"] == group["target"] == "en"
            assert group["total"] == quota
            assert set(group["ids"]) == {
                key for key in expected if f"type:{group['type']}" in rows[key]["tags"]
            }
            full = group["metrics"][FULL_HIT]
            if group["type"] == "unanswerable":
                assert full["value"] is None and full["n_valid"] == 0
            else:
                assert full["n_valid"] == quota


def test_showcase_excludes_only_affected_questions_on_damaged_copies(
    tmp_path, local_model
):
    workspace, rows = open_demo(tmp_path, "en")
    questions = workspace / "git.en.jsonl"
    manifest = questions.with_suffix(".manifest.json")
    aliases = json.loads(manifest.read_text())
    updated = workspace / "corpus/en/git-merge-base.md"
    updated.write_bytes(updated.read_bytes() + b"\nNew revision\n")
    assert (
        invoke(workspace, "ingest", str(workspace / "corpus"), "--collection", "demo")[
            "status"
        ]
        == "published"
    )
    aliases["en/git-merge-base.md"]["normalized_sha256"] = sha256(
        updated.read_bytes()
    ).hexdigest()
    aliases["en/git-diff.md"] = aliases["ja/git-diff.md"]
    manifest.write_text(json.dumps(aliases))
    for key, topic in (
        ("history-02-ja", "topic:log-all-refs-graph"),
        ("history-09-en", "topic:bisect-replay"),
    ):
        rows[key]["tags"] = [
            topic if tag.startswith("topic:") else tag for tag in rows[key]["tags"]
        ]
    rows["history-06-en"]["evidence"] = rows["history-06-ja"]["evidence"]
    rows["working-tree-09-en"]["reference_answer"] = ""
    rows["remotes-09-en"]["reviewed"] = False
    variants = [*rows.values(), rows["working-tree-10-en"]]
    questions.write_text("".join(json.dumps(row) + "\n" for row in variants))

    report = invoke(workspace, "evaluate", "--showcase", "tuning")
    assert report["total"] == 21
    assert {i["case_id"]: i["reason"] for i in report["issues"]} == {
        "history-01-en": "fingerprint_mismatch",
        "history-03-en": "topic_leakage",
        "history-05-en": "topic_leakage",
        "history-06-en": "wrong_target_language",
        "history-07-en": "fingerprint_mismatch",
        "history-09-en": "topic_leakage",
        "working-tree-01-en": "wrong_target_language",
        "working-tree-03-en": "wrong_target_language",
        "working-tree-05-en": "wrong_target_language",
        "working-tree-07-en": "wrong_target_language",
        "working-tree-09-en": "missing_audit",
        "working-tree-10-en": "duplicate_id",
        "remotes-09-en": "needs_review",
    }
    assert len(report["cases"]) == 7
    assert report["metrics"][FULL_HIT]["n_valid"] == 7
    exact = next(g for g in report["showcase"]["groups"] if g["type"] == "exact")
    assert exact["metrics"]["custom.request.stale"]["value"] == 1
    assert exact["metrics"]["custom.request.invalid"]["value"] == 1
    assert exact["metrics"][FULL_HIT]["n_valid"] == 2

    del aliases["en/git-diff.md"]["relative_path"]
    manifest.write_text(json.dumps(aliases))
    assert invoke(workspace, "evaluate", "--showcase", "tuning", status=2) == {
        "error": "invalid evaluation input"
    }


def test_cross_language_runs_use_the_reviewed_target_and_keep_the_source_request(
    tmp_path, local_model
):
    workspace, rows = open_demo(tmp_path, "ja")
    mono = invoke(workspace, "evaluate", "--showcase", "tuning")
    args = ("evaluate", "--showcase", "tuning", "--source-lang", "en")
    cross = invoke(workspace, *args)
    view = cross["showcase"]
    assert view["mode"] == "cross"
    assert {(g["source"], g["target"]) for g in view["groups"]} == {("en", "ja")}
    assert cross["total"] == 20
    assert cross["metrics"][FULL_HIT]["n_valid"] == 16
    for key, case in cross["cases"].items():
        target = view["targets"][key]
        localized = key.removesuffix("-en") + "-ja"
        assert target["id"] == localized
        assert target["evidence"] == mono["showcase"]["targets"][localized]["evidence"]
        assert case["request"] != mono["cases"][localized]["request"]
        for span, expected in zip(
            target["evidence"], rows[localized]["evidence"], strict=True
        ):
            assert "text" not in span
            assert span["start_char"] == expected["start_char"]
            assert span["end_char"] == expected["end_char"]
    baseline = workspace / "baseline.json"
    baseline.write_text(json.dumps(cross))
    del rows["history-01-ja"]
    rows["history-03-ja"]["evidence"] = rows["history-06-ja"]["evidence"]
    rows["history-09-ja"]["reference_answer"] = ""
    (workspace / "git.ja.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows.values())
    )
    repeat = invoke(workspace, *args, "--baseline", str(baseline))
    assert repeat["total"] == cross["total"]
    assert {i["case_id"]: i["reason"] for i in repeat["issues"]} == {
        "history-01-en": "missing_equivalent",
        "history-03-en": "unreviewed_equivalent",
        "history-09-en": "missing_audit",
    }
    assert repeat["metrics"][FULL_HIT]["n_valid"] == 14
    assert repeat["comparison"]["baseline_only"] == [
        "history-01-en",
        "history-03-en",
        "history-09-en",
    ]
    assert not repeat["comparison"]["excluded"]


def test_mixed_showcase_tracks_other_languages_without_filtering_them(
    tmp_path, local_model
):
    demo = invoke(tmp_path, "demo", "--lang", "all", XDG_DATA_HOME=str(tmp_path))
    workspace = Path(demo["workspace"])
    versions = {
        answer["source_key"].split("/")[0]: answer["evidence"]["document_version_id"]
        for answer in demo["answers"]
    }
    args = ("evaluate", "--showcase", "tuning")
    report = invoke(workspace, *args)
    view = report["showcase"]
    assert view["mode"] == "mixed"
    assert report["total"] == 60
    assert report["metrics"][FULL_HIT]["n_valid"] == 48
    assert len(view["groups"]) == 15
    assert {(g["source"], g["target"]) for g in view["groups"]} == {
        (k, k) for k in versions
    }
    competing = 0
    for lang, version in versions.items():
        key = f"working-tree-01-{lang}"
        target = view["targets"][key]
        assert target["id"] == key
        assert target["evidence"][0]["document_version_id"] == version
        for stage, result in report["cases"][key]["stages"].items():
            ranks = target["other_language_ranks"][stage]
            for rank, hit in enumerate(result["hits"], 1):
                doc = hit["document_version_id"]
                if doc in versions.values():
                    assert (rank in ranks) == (doc != version)
                    competing += doc != version
    assert competing > 0
    for old, new in (("git.all", "kubernetes.all"), ("kubernetes.all", "git.en")):
        for suffix in (".jsonl", ".manifest.json"):
            (workspace / (old + suffix)).rename(workspace / (new + suffix))
        error = invoke(workspace, *args, status=2)
        assert "error" in error


def test_negative_cases_require_the_entire_reviewed_target_corpus(
    tmp_path, local_model
):
    workspace, rows = open_demo(tmp_path, "en")
    page = workspace / "corpus/en/git-am.md"
    page.write_bytes(page.read_bytes() + b"\ngit diff --color-words\n")
    assert (
        invoke(workspace, "ingest", str(workspace / "corpus"), "--collection", "demo")[
            "status"
        ]
        == "published"
    )
    for source in ("en", "ja"):
        report = invoke(
            workspace, "evaluate", "--showcase", "tuning", "--source-lang", source
        )
        negatives = {
            key
            for key, row in rows.items()
            if f"lang:{source}" in row["tags"]
            and "split:tuning" in row["tags"]
            and not row["answerable"]
        }
        assert {i["case_id"] for i in report["issues"]} == negatives
        assert {i["status"] for i in report["issues"]} == {"stale"}
        assert len(report["cases"]) == report["metrics"][FULL_HIT]["n_valid"] == 16


def test_showcase_reconciles_missing_questions_and_reports_bad_lines(
    tmp_path, local_model
):
    workspace, rows = open_demo(tmp_path, "en")
    del rows["history-01-en"]
    del rows["history-03-en"]["id"]
    lines = [
        "{" if key == "history-05-en" else json.dumps(row) for key, row in rows.items()
    ]
    lines.append("not JSON")
    (workspace / "git.en.jsonl").write_text("\n".join(lines))
    report = invoke(workspace, "evaluate", "--showcase", "tuning")
    assert report["total"] == 20
    assert len(report["cases"]) == 17
    assert report["metrics"][FULL_HIT]["n_valid"] == 13
    assert {i["case_id"]: i["reason"] for i in report["issues"]} == {
        "history-01-en": "missing_case",
        "history-03-en": "missing_case",
        "history-05-en": "missing_case",
    }
    view = report["showcase"]
    assert {i["line"]: i["reason"] for i in view["input_issues"]} == {
        list(rows).index("history-03-en") + 1: "id: missing",
        list(rows).index("history-05-en") + 1: "invalid_json",
        len(lines): "invalid_json",
    }
    assert all(group["total"] == 4 for group in view["groups"])


def test_pending_group_keeps_metrics_observed_in_other_groups(tmp_path, local_model):
    workspace, rows = open_demo(tmp_path, "en")
    for row in rows.values():
        if {"lang:en", "type:exact", "split:tuning"}.issubset(row["tags"]):
            row["reviewed"] = False
    (workspace / "git.en.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows.values())
    )
    report = invoke(workspace, "evaluate", "--showcase", "tuning")
    exact = next(g for g in report["showcase"]["groups"] if g["type"] == "exact")
    assert exact["metrics"]["custom.request.pending"]["value"] == 4
    assert report["metrics"][FULL_HIT]["n_valid"] == 12
    assert exact["metrics"][FULL_HIT] == {
        "value": None,
        "status": "skipped",
        "reason": "no_valid_samples",
        "n_valid": 0,
    }
