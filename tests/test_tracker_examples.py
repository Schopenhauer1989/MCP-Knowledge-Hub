from pathlib import Path

import pytest

from tests.test_issue_tracker import check_tracker

HEADER = "Progress: completed\nCommits: abcdef0\nVerification: proof.md\n"
ACCEPTANCE = "## 验收条件\n- [x] ok\n"


def write_tracker(root: Path, ticket: str, milestone: str = "- [X] ok\n") -> None:
    plan = root / "planning"
    (plan / "tasks").mkdir(parents=True)
    (plan / "tasks.csv").write_text(
        "id,status,evidence\nM0-01,通过,proof.md\n", encoding="utf-8"
    )
    (root / "proof.md").touch()
    (plan / "tasks/M0.md").write_text(
        "## M0-01\n任务 · [通过](../../proof.md)\n" + milestone, encoding="utf-8"
    )
    issues = root / ".scratch/m0/issues"
    issues.mkdir(parents=True)
    (issues / "01-task.md").write_text("# 01: M0-01\n" + ticket, encoding="utf-8")


@pytest.mark.parametrize(
    "line",
    [
        *HEADER.splitlines(),
        "Commits: invalid",
        "Commits:",
        "Progress:",
        "Verification:",
    ],
)
def test_duplicate_metadata_cannot_hide_behind_a_valid_value(tmp_path: Path, line: str):
    write_tracker(tmp_path, HEADER + f"## 测试边界\n{line}\n" + ACCEPTANCE)
    with pytest.raises(AssertionError, match="M0-01"):
        check_tracker(tmp_path)


@pytest.mark.parametrize(
    "section",
    [
        "正文提及 ## 验收条件\n- [x] ok",
        "## 验收条件\n```md\n- [x] ok\n```",
        "## 验收条件\n## Comments\n- [x] ok",
        "## 验收条件\nComments\n---\n- [x] ok",
    ],
)
def test_only_real_acceptance_items_count(tmp_path: Path, section: str):
    write_tracker(tmp_path, HEADER + section)
    with pytest.raises(AssertionError, match="M0-01"):
        check_tracker(tmp_path)


def test_examples_cannot_supply_the_milestone_checklist(tmp_path: Path):
    write_tracker(tmp_path, HEADER + ACCEPTANCE, "~~~\n- [x] ok\n~~~\n")
    with pytest.raises(AssertionError, match="M0-01"):
        check_tracker(tmp_path)


@pytest.mark.parametrize("heading", ["## 验收条件", "## 验收条件 ##", "验收条件\n---"])
def test_fenced_examples_leave_real_acceptance_intact(tmp_path: Path, heading: str):
    write_tracker(
        tmp_path,
        HEADER
        + "   ~~~md\nProgress: pending\n  ~~~~\n"
        + heading
        + "\n````\n```\n## Comments\n- [ ] todo\n````\n* [X] done\n",
        "- [x] ok\n~~~md\n## M0-01\n- [ ] todo\n~~~\n",
    )
    check_tracker(tmp_path)
