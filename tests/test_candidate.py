import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


@pytest.fixture
def check():
    workflow = yaml.safe_load(Path(".github/workflows/check.yml").read_text())
    return {
        "name": "check",
        "head_sha": "a" * 40,
        "head_branch": "integration/m6-release",
        "run_id": 134,
        "run_attempt": 2,
        "html_url": "https://github.com/example/hub/actions/runs/134/job/567",
        "conclusion": "success",
        "steps": [
            {"name": step["name"], "conclusion": "success"}
            for step in workflow["jobs"]["check"]["steps"]
            if "name" in step
        ],
    }


def review(check, cwd=None):
    return subprocess.run(
        [
            sys.executable,
            str(Path("tools/candidate.py").resolve()),
            "a" * 40,
            "134",
            "2",
        ],
        input=json.dumps({"jobs": [check]}),
        capture_output=True,
        cwd=cwd,
        text=True,
    )


@pytest.mark.parametrize("outcome", [None, "skipped", "failure"])
def test_candidate_requires_clean_install(check, outcome):
    for step in check["steps"].copy():
        if step["name"] == "Clean wheel":
            if outcome is None:
                check["steps"].remove(step)
            else:
                step["conclusion"] = outcome
    result = review(check)
    assert result.returncode != 0 and not result.stdout
    assert "Clean wheel" in result.stderr


@pytest.mark.parametrize(
    ("field", "wrong"),
    [
        ("head_sha", "b" * 40),
        ("head_branch", "main"),
        ("run_id", 133),
        ("run_attempt", 1),
        ("conclusion", "cancelled"),
    ],
)
def test_candidate_rejects_another_build_or_incomplete_job(check, field, wrong):
    result = review({**check, field: wrong})
    assert result.returncode != 0 and not result.stdout
    assert field in result.stderr


def test_candidate_report_links_reviewed_artifacts_without_quality_thresholds(check):
    check["steps"] = [
        step
        for step in check["steps"]
        if step["name"] not in {"Coverage", "Model quality"}
    ]
    result = review(check)
    assert result.returncode == 0, result.stderr
    assert check["head_sha"] in result.stdout
    assert check["html_url"] in result.stdout
    assert "mcp_knowledge_hub-" in result.stdout
    assert "M6-08-clients.md" in result.stdout
    assert "M3-live.md" in result.stdout
    assert "未授权发布" in result.stdout


def test_candidate_without_reviewed_client_matrix_is_incomplete(check, tmp_path):
    manifest = Path("tools/candidate.sha256")
    (tmp_path / "tools").mkdir()
    (tmp_path / manifest).write_text(
        "".join(
            line
            for line in manifest.read_text().splitlines(True)
            if "M6-08-clients.md" not in line
        )
    )
    result = review(check, tmp_path)
    assert result.returncode != 0 and not result.stdout
    assert "M6-08-clients.md" in result.stderr
