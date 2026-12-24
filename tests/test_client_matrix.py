import json
import subprocess
import sys
from itertools import count

import pytest

from tools.client_matrix import CASES, EVIDENCE, REPORT


@pytest.fixture
def record():
    ids = count()

    def identifier():
        return f"{next(ids):032x}"

    def search(hits, status="success"):
        return dict(root=identifier(), status=status, top_k=5, hits=hits)

    return {
        "build": {
            "date": "2026-01-01",
            "runtime": "0" * 40,
            "version": "0.1.0",
            "codex": "codex-cli 0.1.0",
            "system": "Linux x86_64",
            "python": "3.13.0",
            "main": "a" * 64,
            "agent": "b" * 64,
            "files": 1,
            "guide": "c" * 64,
        },
        "trials": [
            dict(
                profile=profile,
                transport=transport,
                guided=guided,
                snapshot=identifier(),
                fault_snapshot=identifier(),
                retry_version="d" * 64,
                alert_version="e" * 64,
                retry=search(5),
                alert=search(5),
                phone=search(5),
                empty=search(0),
                timeout=search(2, "degraded"),
                write_query=search(0, "degraded"),
                denied="ACCESS_DENIED",
                stale="EVIDENCE_UNAVAILABLE",
                agent_events=0,
            )
            for profile, transport, guided in CASES
        ],
        "removed": ["A", "B"],
    }


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "tools.client_matrix", *args],
        text=True,
        capture_output=True,
    )


@pytest.mark.skipif(
    not EVIDENCE.exists() and not REPORT.exists(),
    reason="requires local client records",
)
def test_reviewed_client_evidence_is_reproducible_offline():
    result = cli("verify")
    assert result.returncode == 0, result.stderr
    assert "48 roots" in result.stdout
    report = cli("report")
    assert report.returncode == 0
    assert report.stdout in REPORT.read_text()
    assert "### 故障复测" in report.stdout


def test_report_accepts_explicit_smaller_result_limit(tmp_path, record):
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
def test_reject_incomplete_or_inconsistent_matrix(tmp_path, fault, record):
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
    if fault == "wrong_build":
        assert "candidate mismatch for dist/mcp_knowledge_hub-" in result.stderr


def test_real_client_requires_explicit_consent(tmp_path):
    raw = tmp_path / "raw"
    response = cli("run", raw, "--wheels", tmp_path, "--hub", tmp_path / "hub")
    assert response.returncode != 0 and "--confirm-live" in response.stderr
    assert not raw.exists()
