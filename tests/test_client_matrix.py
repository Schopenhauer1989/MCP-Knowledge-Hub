import json
import subprocess
import sys
from pathlib import Path

import pytest

EVIDENCE = Path("docs/verification/M6-08-clients.json")


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "tools.client_matrix", *args],
        text=True,
        capture_output=True,
    )


def test_reviewed_client_evidence_is_reproducible_offline():
    result = cli("verify")
    assert result.returncode == 0, result.stderr
    assert "48 roots" in result.stdout
    report = cli("report")
    assert report.returncode == 0
    assert report.stdout in EVIDENCE.with_suffix(".md").read_text()
    assert "### 故障复测" in report.stdout


def test_report_accepts_explicit_smaller_result_limit(tmp_path):
    record = json.loads(EVIDENCE.read_text())
    search = record["trials"][0]["retry"]
    search.update(top_k=1, hits=1)
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(record))
    report = cli("report", path)
    assert report.returncode == 0
    assert f"`{search['root']}` (1)" in report.stdout


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "discovery",
        "repeat",
        "wrong_scope",
        "agent",
        "wrong_build",
        "unknown",
        "degraded",
        "hits",
    ],
)
def test_reject_incomplete_or_inconsistent_matrix(tmp_path, fault):
    record = json.loads(EVIDENCE.read_text())
    trials = record["trials"]
    row = trials[0]
    match fault:
        case "missing":
            trials.pop()
        case "discovery":
            del row["retry"]
        case "repeat":
            row["alert"]["root"] = trials[1]["empty"]["root"]
        case "wrong_scope":
            row["denied"] = "success"
        case "agent":
            row["agent_events"] = 1
        case "wrong_build":
            record["build"]["main"] = "1" * 64
        case "unknown":
            row["private"] = "private-sentinel"
        case "degraded":
            row["timeout"]["status"] = "success"
        case "hits":
            row["alert"]["hits"] = 0
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(record))
    result = cli("verify" if fault == "wrong_build" else "report", path)
    assert result.returncode != 0 and not result.stdout
    assert "private-sentinel" not in result.stderr


def test_real_client_requires_explicit_consent(tmp_path):
    raw = tmp_path / "raw"
    response = cli("run", raw, "--wheels", tmp_path, "--hub", tmp_path / "hub")
    assert response.returncode != 0 and "--confirm-live" in response.stderr
    assert not raw.exists()
