import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools.issue_tracker import check_tracker


def run_tool(root: Path, module: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", f"tools.{module}", *args],
        cwd=root,
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
        capture_output=True,
        text=True,
    )


TICKET = ".scratch/m0/issues/02-task.md"
MILESTONE = "planning/tasks/M0.md"
SHEET = "planning/tasks.csv"


def sample_tracker(root: Path, *, checklist: str = "x", depends: str = "") -> None:
    (root / MILESTONE).parent.mkdir(parents=True)
    (root / TICKET).parent.mkdir(parents=True)
    (root / TICKET).write_text(
        "# 02: M0-02\nStatus: ready-for-agent\n\n```\nProgress: example\n```\n"
        f"Progress: pending\n\n## 验收条件\n- [{checklist}] checked\n"
        "## Comments\nProgress: unchanged\n",
        encoding="utf-8",
    )
    (root / MILESTONE).write_text(
        "## M0-01\n任务 · 待开发\n~~~\n## M0-02\n例子 · 待开发\n~~~\n"
        "## M0-02\n\n任务 · 待开发\n- [x] verified\n",
        encoding="utf-8",
    )
    (root / SHEET).write_bytes(
        (
            "\ufeffid,title,depends_on,status,evidence\r\n"
            'M0-01,"unchanged",,待开发,\r\n'
            f'M0-02,"a,b\r\nc",{depends},待开发,\r\n'
        ).encode()
    )
    (root / "proof.md").touch()
    check_tracker(root)


def records(root: Path) -> list[bytes]:
    return [(root / file).read_bytes() for file in (TICKET, MILESTONE, SHEET)]


def progress(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run_tool(root, "progress", "M0-02", *args)


def test_progress_previews_and_updates_only_the_requested_task(tmp_path: Path):
    sample_tracker(tmp_path)
    original = records(tmp_path)
    preview = progress(tmp_path, "in-progress", "--dry-run")
    assert preview.returncode == 0 and "+Progress: in-progress" in preview.stdout
    assert records(tmp_path) == original
    for state in ("in-progress", "blocked", "pending", "verifying"):
        result = progress(tmp_path, state)
        assert result.returncode == 0, result.stderr
        check_tracker(tmp_path)
    ticket, milestone, sheet = records(tmp_path)
    assert ticket == original[0].replace(b"Progress: pending", b"Progress: verifying")
    for actual, previous in ((milestone, original[1]), (sheet, original[2])):
        before, target = previous.rsplit("待开发".encode(), 1)
        assert actual == before + "待验证".encode() + target


def test_completion_syncs_explicit_evidence_and_reviewed_commits(tmp_path: Path):
    sample_tracker(tmp_path)
    result = progress(
        tmp_path, "completed", "--commits", "abcdef0,1234567", "--evidence", "proof.md"
    )
    assert result.returncode == 0, result.stderr
    check_tracker(tmp_path)
    ticket, milestone, sheet = records(tmp_path)
    assert b"Commits: abcdef0,1234567" in ticket and b"Verification: proof.md" in ticket
    assert "[通过](../../proof.md)".encode() in milestone
    assert sheet.endswith("通过,proof.md\r\n".encode())
    assert "0 files updated" in progress(tmp_path, "completed").stdout


@pytest.mark.parametrize(
    ("checklist", "commits", "proof", "message"),
    [
        (" ", "abcdef0", "proof.md", "ticket checklist"),
        ("x", "bad", "proof.md", "Commits"),
        ("x", "abcdef0", "missing.md", "missing evidence"),
        ("x", "abcdef0", "../proof.md", "outside repository"),
    ],
)
def test_invalid_completion_leaves_all_files_intact(
    tmp_path: Path, checklist: str, commits: str, proof: str, message: str
):
    sample_tracker(tmp_path, checklist=checklist)
    original = records(tmp_path)
    result = progress(tmp_path, "completed", "--commits", commits, "--evidence", proof)
    assert result.returncode != 0 and message in result.stderr
    assert records(tmp_path) == original


def test_pending_dependency_allows_blocked_but_prevents_start(tmp_path: Path):
    sample_tracker(tmp_path, depends="M0-01")
    assert progress(tmp_path, "blocked").returncode == 0
    original = records(tmp_path)
    result = progress(tmp_path, "in-progress")
    assert result.returncode != 0 and "M0-01" in result.stderr
    assert records(tmp_path) == original


def test_progress_rolls_back_when_an_output_cannot_be_replaced(tmp_path: Path):
    sample_tracker(tmp_path)
    sheet = tmp_path / SHEET
    actual = sheet.rename(tmp_path / "original.csv")
    sheet.symlink_to(actual)
    original = records(tmp_path)
    assert progress(tmp_path, "in-progress").returncode != 0
    assert sheet.is_symlink() and records(tmp_path) == original
