import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from tests.redaction import assert_redacted


def test_pytest_retains_bounded_redacted_evidence_in_its_own_git_dir(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    shutil.copyfile(Path(__file__).with_name("conftest.py"), tmp_path / "conftest.py")
    test = tmp_path / "test_sample.py"
    test.write_text("""
import pytest
from datetime import datetime, UTC
from mcp_knowledge_hub.observability.history import TraceHistory
from mcp_knowledge_hub.contracts import TraceEvent

@pytest.mark.parametrize("case", range(11),ids=lambda n:f"SECRET-SENTINEL-{n}")
def test_search(tmp_path,case):
    history=TraceHistory(tmp_path)
    for i,(stage,kind) in enumerate([("root","start"),("SECRET-SENTINEL","start"),("bm25","timeout"),("root","degraded")]):
        history(TraceEvent(trace_id="a"*32,span_id="b"*32,event_id=str(i),seq=i+1,
            stage=stage,kind=kind,duration_ms=12.5,timestamp=datetime.now(UTC)))
    assert False,"SECRET-SENTINEL"
""")

    def invoke():
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--tb=no"],
            cwd=tmp_path,
            env=dict(
                os.environ,
                PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            ),
            capture_output=True,
        )

    assert invoke().returncode == 1
    folder = tmp_path / ".git/test-failures"
    saved = sorted(folder.glob("*.json"))
    assert len(saved) == 11
    raw = saved[0].read_text()
    assert_redacted(raw, sentinels=("SECRET-SENTINEL", str(tmp_path)))
    note = json.loads(raw)
    assert note["test"] == "test_search" and note["phase"] == "call"
    assert note["traces"][0]["status"] == "degraded"
    event = note["traces"][0]["events"][-2]
    assert (event["stage"], event["kind"], event["code"], event["duration_ms"]) == (
        "bm25",
        "timeout",
        "TIMEOUT",
        12.5,
    )
    assert saved[0].stat().st_mode & 0o077 == 0
    assert invoke().returncode == 1
    assert len(list(folder.glob("*.json"))) == 20
    assert not saved[0].exists()
    test.write_text("def test_search(): pass\n")
    assert invoke().returncode == 0
    assert saved[-1].is_file()
