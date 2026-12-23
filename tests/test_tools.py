import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tools import handbook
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


def test_milestone_summary_uses_checked_rows_and_is_read_only(tmp_path):
    sample_tracker(tmp_path)
    (tmp_path / "planning/tasks/M01.md").write_text("## M01-01\n任务 · 待开发\n")
    with (tmp_path / SHEET).open("a") as stream:
        stream.write("M01-01,other,,待开发,\n")
    result = progress(
        tmp_path, "completed", "--commits", "abcdef0", "--evidence", "proof.md"
    )
    assert result.returncode == 0, result.stderr
    original = records(tmp_path)
    report = run_tool(tmp_path, "progress", "M0", "summary")
    assert report.returncode == 0, report.stderr
    assert report.stdout.splitlines() == [
        "M0  已完成 1/2  未完成 1",
        "可启动工单  无",
        "M0-01  待开发  unchanged  缺工单",
        f"M0-02  通过  a,b c  proof.md  {TICKET}  测试边界缺失",
    ]
    for args in [("M9", "summary"), ("M0", "summary", "--ticket-items", "1")]:
        assert run_tool(tmp_path, "progress", *args).returncode != 0
    assert records(tmp_path) == original
    (tmp_path / "proof.md").unlink()
    invalid = run_tool(tmp_path, "progress", "M0", "summary")
    assert invalid.returncode != 0 and "missing evidence" in invalid.stderr


def test_summary_uses_actual_ticket_and_cross_milestone_dependencies(tmp_path):
    sample_tracker(tmp_path, depends="M1-07 M0-01")
    (tmp_path / "planning/tasks/M1.md").write_text("## M1-07\n任务 · 待开发\n")
    sheet = tmp_path / SHEET
    with sheet.open("a") as stream:
        stream.write("M1-07,external,,待开发,\n")
    ticket = tmp_path / TICKET
    raw = ticket.read_text().replace(
        "## 验收条件",
        "## 测试边界\n用户已确认（2026-12-22）\n- 通过 CLI 检查。\n## 验收条件",
    )
    ticket.write_text(raw)

    def summary():
        result = run_tool(tmp_path, "progress", "M0", "summary")
        assert result.returncode == 0, result.stderr
        return result.stdout

    assert "未完成依赖 M1-07、M0-01" in summary()
    sheet.write_text(sheet.read_text().replace("M1-07 M0-01", ""))
    assert "可启动工单  M0-02" in summary()
    for change in [
        raw.replace("## 验收条件", "待确认\n- 新边界\n## 验收条件"),
        raw.replace("ready-for-agent", "ready-for-human"),
        raw.replace("用户已确认（2026-12-22）", "`用户已确认（2026-12-22）`"),
    ]:
        ticket.write_text(change)
        assert "可启动工单  无" in summary()
    assert "测试边界待确认" in summary()
    ticket.write_text(raw)
    assert progress(tmp_path, "in-progress").returncode == 0
    assert "可启动工单  无" in summary()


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


def test_progress_marks_only_listed_acceptance_items(tmp_path: Path):
    sample_tracker(tmp_path, checklist=" ")
    ticket = tmp_path / TICKET
    task = tmp_path / MILESTONE
    ticket.write_bytes(
        ticket.read_text()
        .replace(
            "## 验收条件", "- [ ] unrelated\n验收条件\n---\n~~~\n- [ ] example\n~~~"
        )
        .replace("## Comments", "  * [ ] second\n## Comments\n- [ ] later")
        .replace("\n", "\r\n")
        .encode()
    )
    task.write_bytes(
        task.read_text()
        .replace("任务 · 待开发\n~~~", "任务 · 待开发\n- [ ] unrelated\n~~~")
        .replace(
            "- [x] verified", "```\n- [ ] example\n```\n- [ ] deliver\n- [ ] verify"
        )
        .replace("\n", "\r\n")
        .encode()
    )
    original = records(tmp_path)
    listing = progress(tmp_path, "list")
    assert listing.stdout.splitlines() == [
        "ticket 1 [ ] checked",
        "ticket 2 [ ] second",
        "milestone 1 [ ] deliver",
        "milestone 2 [ ] verify",
    ]
    args = ("verifying", "--ticket-items", "2", "--milestone-items", "1,2")
    preview = progress(tmp_path, *args, "--dry-run")
    assert "+  * [x] second" in preview.stdout
    assert records(tmp_path) == original
    assert progress(tmp_path, *args).returncode == 0
    assert ticket.read_bytes() == original[0].replace(
        b"Progress: pending", b"Progress: verifying"
    ).replace(b"[ ] second", b"[x] second")
    assert task.read_bytes() == original[1].replace(
        "任务 · 待开发\r\n```".encode(), "任务 · 待验证\r\n```".encode()
    ).replace(b"[ ] deliver", b"[x] deliver").replace(b"[ ] verify", b"[x] verify")
    partial = records(tmp_path)
    result = progress(
        tmp_path, "completed", "--commits", "abcdef0", "--evidence", "proof.md"
    )
    assert "ticket checklist" in result.stderr and "unchecked: 1" in result.stderr
    assert records(tmp_path) == partial


@pytest.mark.parametrize("value", ["0", "-1", "1,1", "1,2", "all", ""])
def test_invalid_item_selection_never_changes_files(tmp_path: Path, value: str):
    sample_tracker(tmp_path, checklist=" ")
    original = records(tmp_path)
    result = progress(
        tmp_path, "verifying", "--ticket-items", "1", "--milestone-items", value
    )
    assert result.returncode != 0
    assert records(tmp_path) == original


def test_completion_requires_current_verification_in_checkout(tmp_path: Path):
    sample_tracker(tmp_path, checklist=" ")

    def git(*args: str):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                *args,
            ],
            cwd=tmp_path,
            text=True,
        ).strip()

    git("init", "-q")
    git("commit", "--allow-empty", "-m", "implementation")
    implementation = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-m", "integrated")
    head = git("rev-parse", "HEAD")
    args = (
        "completed",
        "--commits",
        implementation[:7],
        "--evidence",
        "proof.md",
        "--ticket-items",
        "1",
    )
    proof = tmp_path / "proof.md"
    before = records(tmp_path)
    for invalid in (
        "",
        f"Verified-HEAD: {implementation}",
        f"```\nVerified-HEAD: {head}\n```",
        f"Verified-HEAD: {head}\nVerified-HEAD: {head}",
    ):
        proof.write_text(invalid)
        result = progress(tmp_path, *args)
        assert result.returncode != 0 and "Verified-HEAD" in result.stderr
        assert records(tmp_path) == before
    proof.write_text(f"# Evidence\n\nVerified-HEAD: {head}\n")
    result = progress(tmp_path, *args)
    assert result.returncode == 0, result.stderr
    check_tracker(tmp_path)
    git("commit", "--allow-empty", "-m", "acceptance")
    assert "0 files updated" in progress(tmp_path, "completed").stdout


def ci_targets():
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/check.yml"
    steps = yaml.safe_load(workflow.read_text())["jobs"]["check"]["steps"]
    return [
        step["run"].split()[1]
        for step in steps
        if step.get("run", "").startswith("make check")
    ]


@pytest.fixture
def verification_repo(tmp_path: Path):
    sample_tracker(tmp_path, checklist=" ")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="example"\nversion="1"\ndependencies=["pydantic>=2"]\n'
        '[dependency-groups]\ndev=[{include-group="install-test"}]\n'
        'install-test=["pytest>=9"]\n'
    )
    (tmp_path / "test_example.py").write_text(
        "def test_example():\n    print('PRIVATE-CONTENT')\n"
    )
    (tmp_path / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    (tmp_path / "Makefile").write_text(
        "check-base-install:\n\t@echo preflight\n"
        f"{' '.join(ci_targets())}:\n"
        '\t@echo "unstructured PRIVATE-CONTENT"\n'
        f'\t@"{sys.executable}" -m pytest -q --junitxml="$(JUNIT_XML)" test_example.py\n'
    )

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("add", ".")
    git("commit", "-qm", "implementation")
    return git


@pytest.mark.parametrize(
    "options", [("--all",), ("--offline", "--all", "--check", "check-tokenizers")]
)
def test_verify_all_matches_ci_once_even_with_explicit_checks(
    tmp_path, verification_repo, options
):
    result = progress(tmp_path, "verify", *options)
    assert result.returncode == 0, result.stderr
    assert [
        line.split("`")[1]
        for line in result.stdout.splitlines()
        if line.startswith("- `make ")
    ] == [f"make {target}" for target in ci_targets()]
    assert progress(tmp_path, "list", "--all").returncode != 0


def test_verify_creates_redacted_evidence_without_deciding_acceptance(
    tmp_path: Path, verification_repo
):
    head = verification_repo("rev-parse", "HEAD")
    original = records(tmp_path)
    proof = "docs/verification/M0-02.md"
    result = progress(tmp_path, "verify", "--offline", "--evidence", proof)
    assert result.returncode == 0, result.stderr
    draft = (tmp_path / proof).read_text()
    assert draft.count("Verified-HEAD:") == 1 and f"Verified-HEAD: {head}" in draft
    assert "make check" in draft and "make check-embedding-offline" in draft
    assert draft.count("1 passed") == 2
    assert "Python" in draft and "pydantic" in draft
    assert f"pytest {pytest.__version__}" in draft
    assert "PRIVATE-CONTENT" not in draft and str(tmp_path) not in draft
    assert "替身" in draft and "失败原因" in draft and "限制" in draft
    assert records(tmp_path) == original
    assert progress(tmp_path, "verify", "--evidence", proof).returncode != 0
    assert (tmp_path / proof).read_text() == draft
    complete = progress(
        tmp_path,
        "completed",
        "--ticket-items",
        "1",
        "--commits",
        head,
        "--evidence",
        proof,
    )
    assert complete.returncode == 0, complete.stderr


@pytest.mark.parametrize(
    "recipe",
    [
        "false",
        "true",
        'echo broken > "$(JUNIT_XML)"',
        'echo \'<testsuites><testsuite tests="1" errors="0" failures="1" skipped="0"><testcase><failure/></testcase></testsuite></testsuites>\' > "$(JUNIT_XML)"',
    ],
)
def test_verify_rejects_failure_or_missing_and_invalid_reports(
    tmp_path, verification_repo, recipe
):
    (tmp_path / "Makefile").write_text(f"check:\n\t@{recipe}\n")
    verification_repo("commit", "-am", "invalid check")
    result = progress(tmp_path, "verify", "--evidence", "out.md")
    assert result.returncode != 0 and "check" in result.stderr
    assert "Verified-HEAD:" not in result.stdout
    assert not (tmp_path / "out.md").exists()
    diagnostic = json.loads((tmp_path / ".git/last-check-failure.json").read_text())
    assert diagnostic["reason"] == (
        "command_failed" if recipe == "false" else "invalid_junit"
    )


def test_verify_rejects_changed_checkout(tmp_path, verification_repo):
    with (tmp_path / "Makefile").open("a") as f:
        f.write("\t@git commit --allow-empty -qm changed\n")
    dirty = progress(tmp_path, "verify")
    assert dirty.returncode != 0 and "clean" in dirty.stderr
    verification_repo("commit", "-am", "change during check")
    changed = progress(tmp_path, "verify")
    assert changed.returncode != 0 and "HEAD" in changed.stderr
    assert "Verified-HEAD:" not in changed.stdout


def test_verify_can_stream_draft_outside_clean_checkout(tmp_path, verification_repo):
    result = progress(tmp_path, "verify")
    assert result.returncode == 0, result.stderr
    assert "PRIVATE-CONTENT" not in result.stdout
    assert (
        "make check" in result.stdout and "check-embedding-offline" not in result.stdout
    )
    assert verification_repo("status", "--porcelain") == ""
    for path in ("../outside.md", "proof.md", "out.txt"):
        invalid = progress(tmp_path, "verify", "--evidence", path)
        assert invalid.returncode != 0 and "new repository-relative" in invalid.stderr


def test_verify_combines_special_checks_and_reviewed_markdown(
    tmp_path, verification_repo
):
    manual = "## 专项验收结论\n\n通过。\n\n### 限制\n\n仅验证示例。\n"
    (tmp_path / "proof.md").write_text(manual)
    (tmp_path / "test_special.py").write_text(
        "def test_plugin(record_testsuite_property):\n"
        "    record_testsuite_property('dependency', 'plugin 1.2.3')\n"
        "    record_testsuite_property('other', 'PRIVATE-CONTENT')\n"
        "    record_testsuite_property('rerank', 'test/model@' + 'a'*40 + ' batch_size=2 duration_ms=1.00 output=' + 'c'*64)\n"
    )
    with (tmp_path / "Makefile").open("a") as f:
        f.write(
            "check-special:\n"
            f'\t@"{sys.executable}" -m pytest -q --junitxml="$(JUNIT_XML)" test_example.py test_special.py\n'
        )
    verification_repo("add", ".")
    verification_repo("commit", "-m", "add special check")
    result = progress(
        tmp_path,
        "verify",
        "--offline",
        "--check",
        "check-special",
        "--manual",
        "proof.md",
        "--evidence",
        "out.md",
    )
    assert result.returncode == 0, result.stderr
    proof = (tmp_path / "out.md").read_text()
    assert "make check-embedding-offline" in proof
    assert "`make check-special` 通过。2 passed, 0 skipped。plugin 1.2.3" in proof
    assert "batch_size=2 duration_ms=1.00 output=" + "c" * 64 in proof
    assert proof.endswith(manual) and "待填写" not in proof
    assert "PRIVATE-CONTENT" not in proof and str(tmp_path) not in proof


def test_verify_requires_a_fresh_report_for_each_check(tmp_path, verification_repo):
    with (tmp_path / "Makefile").open("a") as f:
        f.write("check-extra:\n\t@echo 'all tests passed'\n")
    verification_repo("commit", "-am", "missing report")
    result = progress(
        tmp_path, "verify", "--check", "check-extra", "--evidence", "out.md"
    )
    assert result.returncode != 0 and "make check-extra" in result.stderr
    assert "JUnit" in result.stderr and not (tmp_path / "out.md").exists()


@pytest.mark.parametrize("manual", ["  \n", "## 结论\nVerified-HEAD: fake\n"])
def test_verify_rejects_empty_or_conflicting_observations(
    tmp_path, verification_repo, manual
):
    (tmp_path / "proof.md").write_text(manual)
    verification_repo("commit", "-am", "invalid manual content")
    result = progress(tmp_path, "verify", "--manual", "proof.md")
    assert result.returncode != 0 and "manual" in result.stderr
    assert not result.stdout


def acceptance_args(root: Path, git) -> tuple[str, ...]:
    (root / "proof.md").write_text("## 验收结论\n\n通过。仅验证本地示例。\n")
    git("commit", "-am", "review observations")
    return (
        "accept",
        "--manual",
        "proof.md",
        "--commits",
        git("rev-parse", "--short", "HEAD"),
        "--ticket-items",
        "1",
    )


@pytest.fixture
def handbook_repo(tmp_path, verification_repo):
    root = Path(__file__).resolve().parents[1]
    shutil.copyfile(root / ".gitignore", tmp_path / ".gitignore")
    template = tmp_path / handbook.TEMPLATE
    template.parent.mkdir(parents=True)
    shutil.copyfile(root / handbook.TEMPLATE, template)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/00-example.md").write_text(
        "# 说明\n\n[任务](../planning/tasks/M0.md#m0-02)\n"
    )
    for source in handbook.contents(tmp_path):
        target = tmp_path / source
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                "# Example\n\nSample\n" if source.suffix == ".md" else "name\nvalue\n"
            )
    result = run_tool(tmp_path, "handbook")
    assert result.returncode == 0, result.stderr
    verification_repo("add", ".")
    verification_repo("commit", "-qm", "add handbook")
    return verification_repo


def test_fresh_checkout_validates_and_accepts_without_local_html(
    tmp_path, handbook_repo
):
    git = handbook_repo
    output = tmp_path / handbook.OUTPUT
    output.unlink()
    assert git("status", "--porcelain") == ""
    assert run_tool(tmp_path, "handbook", "--check-sources").returncode == 0
    result = progress(tmp_path, *acceptance_args(tmp_path, git))
    assert result.returncode == 0, result.stderr
    assert not output.exists()
    assert run_tool(tmp_path, "handbook").returncode == 0
    assert "1/2</b>任务通过" in output.read_text()
    assert git("status", "--porcelain") == ""
    (tmp_path / handbook.TEMPLATE).write_text("<html></html>")
    assert run_tool(tmp_path, "handbook", "--check-sources").returncode != 0


def test_handbook_detects_drift_and_refreshes_on_progress(tmp_path, handbook_repo):
    output = tmp_path / handbook.OUTPUT
    original = output.read_bytes()
    assert b'href="#page7-m0-02"' in original
    source = tmp_path / "README.md"
    source.write_text("# Updated\n\n<script>alert(1)</script>\n")
    stale = run_tool(tmp_path, "handbook", "--check")
    assert stale.returncode != 0 and "make docs" in stale.stderr
    assert output.read_bytes() == original
    assert run_tool(tmp_path, "handbook").returncode == 0
    updated = output.read_text()
    assert "Updated" in updated and "&lt;script&gt;alert(1)" in updated
    assert run_tool(tmp_path, "handbook").returncode == 0
    assert output.read_text() == updated
    preview = progress(tmp_path, "in-progress", "--dry-run")
    assert str(handbook.OUTPUT) in preview.stdout and output.read_text() == updated
    assert progress(tmp_path, "in-progress").returncode == 0
    assert "<td>进行中</td>" in output.read_text()
    assert run_tool(tmp_path, "handbook", "--check").returncode == 0


def test_accept_refreshes_local_handbook_without_committing_it(tmp_path, handbook_repo):
    git = handbook_repo
    result = progress(tmp_path, *acceptance_args(tmp_path, git))
    assert result.returncode == 0, result.stderr
    assert git("status", "--porcelain") == ""
    html = (tmp_path / handbook.OUTPUT).read_text()
    assert not git("ls-files", str(handbook.OUTPUT))
    assert "1/2</b>任务通过" in html
    assert 'href="docs/verification/M0-02.md">通过</a>' in html
    assert run_tool(tmp_path, "handbook", "--check").returncode == 0


def test_accept_previews_then_commits_only_the_verified_task(
    tmp_path, verification_repo
):
    git = verification_repo
    args = acceptance_args(tmp_path, git)
    head = git("rev-parse", "HEAD")
    proof = "docs/verification/M0-02.md"
    preview = progress(tmp_path, *args, "--offline", "--dry-run")
    assert preview.returncode == 0, preview.stderr
    assert "+Progress: completed" in preview.stdout and proof in preview.stdout
    assert git("status", "--porcelain") == "" and git("rev-parse", "HEAD") == head

    result = progress(tmp_path, *args, "--offline")
    assert result.returncode == 0, result.stderr
    assert git("rev-parse", "HEAD^") == head
    assert git("status", "--porcelain") == ""
    assert set(git("diff", "--name-only", head, "HEAD").splitlines()) == {
        TICKET,
        MILESTONE,
        SHEET,
        proof,
    }
    check_tracker(tmp_path)
    evidence = (tmp_path / proof).read_text()
    assert f"Verified-HEAD: {head}" in evidence
    assert "make check-embedding-offline" in evidence
    assert evidence.endswith((tmp_path / "proof.md").read_text())
    assert "PRIVATE-CONTENT" not in evidence
    assert progress(tmp_path, *args).returncode != 0
    assert (tmp_path / proof).read_text() == evidence


def test_accept_requires_explicit_review_and_a_clean_checkout(
    tmp_path, verification_repo
):
    git = verification_repo
    args = acceptance_args(tmp_path, git)
    head = git("rev-parse", "HEAD")
    original = records(tmp_path)
    for invalid, reason in [
        (args[:1] + args[3:], "--manual"),
        (args[:3] + args[5:], "--commits"),
        (args[:-2], "ticket checklist"),
        ((*args, "--commits", "fffffff"), "verified history"),
        ((*args, "--evidence", "proof.md"), "new repository-relative"),
    ]:
        result = progress(tmp_path, *invalid)
        assert result.returncode != 0 and reason in result.stderr
    (tmp_path / "other").write_text("in progress")
    git("add", "other")
    result = progress(tmp_path, *args)
    assert result.returncode != 0 and "clean" in result.stderr
    assert git("rev-parse", "HEAD") == head
    assert git("diff", "--cached", "--name-only") == "other"
    assert records(tmp_path) == original
    assert not (tmp_path / "docs/verification/M0-02.md").exists()


@pytest.mark.parametrize("failure", ["check", "commit"])
def test_failed_acceptance_leaves_no_partial_records(
    tmp_path, verification_repo, failure
):
    git = verification_repo
    args = acceptance_args(tmp_path, git)
    if failure == "check":
        (tmp_path / "Makefile").write_text("check:\n\t@false\n")
        git("commit", "-am", "failing check")
    else:
        hook = tmp_path / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        git("config", "core.hooksPath", str(hook.parent))
    head = git("rev-parse", "HEAD")
    original = records(tmp_path)
    result = progress(tmp_path, *args)
    assert result.returncode != 0 and failure in result.stderr
    assert git("rev-parse", "HEAD") == head
    assert git("status", "--porcelain") == ""
    assert records(tmp_path) == original
    assert not (tmp_path / "docs/verification/M0-02.md").exists()


def offline_hook_project(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="example"\nversion="1"\nrequires-python=">=3.13"\ndependencies=[]\n'
        "[project.optional-dependencies]\nzh=[]\nja=[]\n"
    )
    with (tmp_path / ".gitignore").open("a") as ignore:
        ignore.write(".venv/\n")
    subprocess.run(["uv", "lock", "--offline"], cwd=tmp_path, check=True)


def hook_runner(tmp_path, hooks):
    def run(script, **env):
        return subprocess.run(
            ["bash", str(hooks / script)],
            cwd=tmp_path,
            env=dict(
                os.environ,
                PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                UV_OFFLINE="1",
                **env,
            ),
            capture_output=True,
            text=True,
        )

    return run


@pytest.fixture
def prepared_checks(tmp_path, verification_repo, tmp_path_factory):
    git = verification_repo
    offline_hook_project(tmp_path)
    git("add", ".")
    args = acceptance_args(tmp_path, git)
    hooks = tmp_path_factory.mktemp("accept") / "reviewer's files"
    head = git("rev-parse", "HEAD")
    result = progress(tmp_path, *args, "--all", "--prepare", str(hooks))
    assert result.returncode == 0, result.stderr
    assert git("status", "--porcelain") == "" and git("rev-parse", "HEAD") == head

    return git, hooks, hook_runner(tmp_path, hooks)


@pytest.mark.parametrize(
    "changed",
    ["pyproject.toml", "uv.lock", "src/app.py", "agent/plugin.py", "notes.md"],
)
def test_prepare_checks_install_changes_before_writing_handoff(
    tmp_path, tmp_path_factory, verification_repo, changed
):
    git = verification_repo
    path = tmp_path / changed
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        stream.write("\n")
    with (tmp_path / "Makefile").open("a") as stream:
        stream.write("check-base-install: fail-install\nfail-install:\n\t@false\n")
    git("add", ".")
    git("commit", "-qm", "candidate")
    candidate = git("rev-parse", "--short", "HEAD")
    args = list(acceptance_args(tmp_path, git))
    pos = args.index("--commits") + 1
    args[pos] = f"{candidate},{args[pos]}"
    hooks = tmp_path_factory.mktemp("prepare") / "handoff"
    result = progress(tmp_path, *args, "--prepare", str(hooks))
    if changed == "notes.md":
        assert result.returncode == 0 and (hooks / "handoff.json").is_file()
    else:
        assert result.returncode != 0 and "check-base-install" in result.stderr
        assert not hooks.exists()
    assert git("status", "--porcelain") == ""


def test_prepare_emits_bound_handoff(tmp_path, prepared_checks):
    git, hooks, run = prepared_checks
    path = hooks / "handoff.json"
    handoff = json.loads(path.read_bytes())
    assert handoff["task"] == str(tmp_path)
    assert handoff["ticket"] == "M0-02"
    assert handoff["topic"] == git("branch", "--show-current")
    assert handoff["head"] == git("rev-parse", "HEAD")
    assert handoff["target"] is None
    assert handoff["files"] == {
        name: hashlib.sha256((hooks / name).read_bytes()).hexdigest()
        for name in ("check.sh", "record.sh", "observations.md")
    }
    assert "通过。" not in path.read_text()


def test_accept_prepares_reusable_worktree_checks_and_rejects_stale_results(
    tmp_path, prepared_checks
):
    git, hooks, run = prepared_checks
    checked = run("check.sh")
    assert checked.returncode == 0, checked.stderr
    assert git("status", "--porcelain") == ""
    retry = run("check.sh")
    assert retry.returncode == 0 and "Reused checks" in retry.stderr
    assert "unstructured" not in retry.stderr
    git("commit", "--allow-empty", "-m", "new target")
    head = git("rev-parse", "HEAD")
    stale = run("record.sh")
    assert stale.returncode != 0 and "Verified-HEAD" in stale.stderr
    assert git("status", "--porcelain") == ""
    for script in ("check.sh", "record.sh", "check.sh"):
        result = run(script)
        assert result.returncode == 0, result.stderr
    assert "tracker validated" in result.stderr and "unstructured" not in result.stderr
    assert git("rev-parse", "HEAD^") == head
    assert git("status", "--porcelain") == ""
    proof = (tmp_path / "docs/verification/M0-02.md").read_text()
    assert f"Verified-HEAD: {head}" in proof and "check-embedding-offline" in proof
    assert proof.count("`make check-tokenizers`") == 1
    check_tracker(tmp_path)


@pytest.mark.parametrize(
    "change", ["report.md", "observations.md", "check.sh", "env", "checks"]
)
def test_changed_verification_inputs_cannot_reuse_or_publish(prepared_checks, change):
    git, hooks, run = prepared_checks
    head = git("rev-parse", "HEAD")
    assert run("check.sh").returncode == 0
    env = {}
    if change == "env":
        env["MKH_TEST_ENV"] = "different"
    elif change == "checks":
        script = hooks / "check.sh"
        script.write_text(
            script.read_text().replace("--check check-embedding-offline", "")
        )
    else:
        with (hooks / change).open("a") as stream:
            stream.write("\n")
    refused = run("record.sh", **env)
    assert refused.returncode != 0
    category = {
        "report.md": "report",
        "observations.md": "observations",
        "check.sh": "scripts",
        "env": "environment",
        "checks": "scripts",
    }[change]
    assert "Cannot reuse" in refused.stderr and category in refused.stderr
    assert "MKH_TEST_ENV" not in refused.stderr and "different" not in refused.stderr
    assert git("rev-parse", "HEAD") == head
    result = run("check.sh", **env)
    assert result.returncode == 0 and "unstructured" in result.stderr
    if change == "checks":
        assert run("record.sh").returncode != 0


def test_extra_commit_content_requires_full_reverification(tmp_path, prepared_checks):
    git, hooks, run = prepared_checks
    assert run("check.sh").returncode == 0
    hook = tmp_path / ".git/hooks/post-commit"
    hook.write_text(
        '#!/bin/sh\nrm "$0"\necho extra > extra\ngit add extra\ngit commit --amend --no-edit -q\n'
    )
    hook.chmod(0o755)
    git("config", "core.hooksPath", str(hook.parent))
    result = run("record.sh")
    assert result.returncode == 0, result.stderr
    assert "extra" in git("diff", "--name-only", "HEAD^", "HEAD")
    checked = run("check.sh")
    assert checked.returncode == 0 and "unstructured" in checked.stderr


def test_milestone_accept_requires_every_ticket_before_checks(
    tmp_path, verification_repo
):
    head = verification_repo("rev-parse", "HEAD")
    result = run_tool(tmp_path, "progress", "M0", "accept", "--all")
    assert result.returncode != 0
    assert "M0-01, M0-02" in result.stderr
    assert "PRIVATE-CONTENT" not in result.stderr
    assert verification_repo("rev-parse", "HEAD") == head
    assert verification_repo("status", "--porcelain") == ""


@pytest.fixture
def completed_milestone(tmp_path, handbook_repo):
    git = handbook_repo
    path = tmp_path / SHEET
    path.write_text(path.read_text().replace('M0-01,"unchanged",,待开发,\n', ""))
    path = tmp_path / MILESTONE
    path.write_text("## M0-02" + path.read_text().rsplit("## M0-02", 1)[1])
    review = tmp_path / "docs/verification/M0-review.md"
    review.parent.mkdir(parents=True)
    review.write_text("## 复审\n\n独立复查结果。\n")
    (tmp_path / handbook.MATRIX).write_text(
        "# 验收矩阵\n\n**完整首版缺口**　Live 未验证。\n"
    )
    assert run_tool(tmp_path, "handbook").returncode == 0
    git("add", ".")
    git("commit", "-qm", "add review")
    result = progress(tmp_path, *acceptance_args(tmp_path, git))
    assert result.returncode == 0, result.stderr
    return git


@pytest.mark.parametrize("manual", [False, True])
def test_milestone_handoff_binds_review_and_checks_the_recorded_commit(
    tmp_path, tmp_path_factory, completed_milestone, manual
):
    git = completed_milestone
    (tmp_path / handbook.OUTPUT).unlink()
    offline_hook_project(tmp_path)
    git("add", ".")
    git("commit", "-qm", "offline environment")
    args = ["progress", "M0", "accept", "--all"]
    if manual:
        args.extend(["--manual", "proof.md"])
    base = tmp_path_factory.mktemp("milestone handoff")

    def prepare(name):
        hooks = base / name
        head = git("rev-parse", "HEAD")
        result = run_tool(tmp_path, *args, "--prepare", str(hooks))
        assert result.returncode == 0, result.stderr
        assert "unstructured" not in result.stderr
        assert git("status", "--porcelain") == "" and git("rev-parse", "HEAD") == head
        path = hooks / "handoff.json"
        assert result.stdout.strip() == str(path)
        manifest = json.loads(path.read_bytes())
        assert manifest["head"] == head and manifest["ticket"] == "M0"
        return hook_runner(tmp_path, hooks)

    stale = prepare("old")
    git("commit", "--allow-empty", "-qm", "incoming change")
    head = git("rev-parse", "HEAD")
    stopped = stale("check.sh")
    assert stopped.returncode != 0 and "prepare again" in stopped.stderr
    assert stale("record.sh").returncode != 0
    run = prepare("reviewed")
    assert run("record.sh").returncode != 0
    checked = run("check.sh")
    assert checked.returncode == 0, checked.stderr
    assert checked.stderr.count("unstructured") == len(ci_targets())
    assert run("record.sh", MKH_TEST_ENV="changed").returncode != 0
    assert git("rev-parse", "HEAD") == head
    recorded = run("record.sh")
    assert recorded.returncode == 0, recorded.stderr
    assert "unstructured" not in recorded.stderr
    path = f"docs/verification/M0/{head}.md"
    assert git("diff", "--name-only", head) == path
    proof = (tmp_path / path).read_text()
    assert f"Verified-HEAD: {head}" in proof and "M0-02.md" in proof
    assert ("仅验证本地示例" in proof) == manual
    assert proof.count("## 集成验收") == 1
    final = run("check.sh")
    assert final.returncode == 0, final.stderr
    assert "tracker validated" in final.stderr and "unstructured" not in final.stderr
    assert run("record.sh").returncode != 0
    assert not (tmp_path / handbook.OUTPUT).exists()
    assert run_tool(tmp_path, "handbook").returncode == 0
    assert path in (tmp_path / handbook.OUTPUT).read_text()
    git("commit", "--allow-empty", "-qm", "later change")
    assert run("check.sh").returncode != 0


def test_summary_reports_only_missing_committed_worktree_evidence(
    tmp_path, tmp_path_factory, completed_milestone
):
    git = completed_milestone
    other = tmp_path_factory.mktemp("side") / "integration branch"
    git("worktree", "add", "-b", "integration/M0", str(other))
    result = run_tool(other, "progress", "M0", "accept", "--all")
    assert result.returncode == 0, result.stderr
    head = git("rev-parse", "HEAD")
    path = f"docs/verification/M0/{head}.md"
    git("switch", "-qc", "prior", "HEAD^")
    summary = run_tool(tmp_path, "progress", "M0", "summary")
    assert summary.returncode == 0, summary.stderr
    assert "已完成 0/1" in summary.stdout
    assert "其他工作区 integration/M0" in summary.stdout and path in summary.stdout
    assert not (tmp_path / path).exists()
    assert git("status", "--porcelain") == ""
    git("merge", "--ff-only", "integration/M0")
    published = run_tool(tmp_path, "progress", "M0", "summary")
    assert "已完成 1/1" in published.stdout and path in published.stdout
    assert "其他工作区" not in published.stdout


def test_milestone_accept_records_integrated_commit_and_distinct_release_gap(
    tmp_path, completed_milestone
):
    git = completed_milestone
    head = git("rev-parse", "HEAD")
    report = run_tool(tmp_path, "progress", "M0", "summary")
    assert "里程碑待验收" in report.stdout
    assert "M0-review.md" in report.stdout and "Live 未验证" in report.stdout
    args = ("progress", "M0", "accept", "--all")
    preview = run_tool(tmp_path, *args, "--dry-run")
    assert preview.returncode == 0, preview.stderr
    assert head in preview.stdout and git("status", "--porcelain") == ""
    result = run_tool(tmp_path, *args)
    assert result.returncode == 0, result.stderr
    path = f"docs/verification/M0/{head}.md"
    assert git("rev-parse", "HEAD^") == head
    assert git("diff", "--name-only", head) == path
    assert git("status", "--porcelain") == ""
    proof = (tmp_path / path).read_text()
    assert f"Verified-HEAD: {head}" in proof
    assert "M0-review.md" in proof and "M0-02.md" in proof
    assert proof.count("`make ") == len(ci_targets())
    assert "待填写" not in proof and "PRIVATE-CONTENT" not in proof
    report = run_tool(tmp_path, "progress", "M0", "summary")
    assert path in report.stdout and "Live 未验证" in report.stdout
    assert "里程碑待验收" not in report.stdout
    assert run_tool(tmp_path, "handbook", "--check").returncode == 0
    html = (tmp_path / handbook.OUTPUT).read_text()
    assert path in html and "独立复查结果" in html

    evidence = tmp_path / path
    evidence.write_text(proof.replace("make check-optional-install", "removed"))
    assert run_tool(tmp_path, "progress", "M0", "summary").returncode != 0
    evidence.write_text(
        proof.replace(f"Verified-HEAD: {head}", "Verified-HEAD: altered")
    )
    invalid = run_tool(tmp_path, "progress", "M0", "summary")
    assert invalid.returncode != 0 and "Verified-HEAD" in invalid.stderr
    assert run_tool(tmp_path, "handbook").returncode != 0


def test_milestone_requires_review_and_all_checks(tmp_path, completed_milestone):
    git = completed_milestone
    review = tmp_path / "docs/verification/M0-review.md"
    review.write_text("   \n")
    assert run_tool(tmp_path, "handbook").returncode == 0
    git("commit", "-am", "empty review")
    for flags in ((), ("--all",), ("--all", "--ticket-items", "1")):
        rejected = run_tool(tmp_path, "progress", "M0", "accept", *flags)
        assert rejected.returncode != 0
        assert "PRIVATE-CONTENT" not in rejected.stderr
        assert git("status", "--porcelain") == ""
    review.unlink()
    assert run_tool(tmp_path, "handbook").returncode == 0
    git("commit", "-am", "no review")
    head = git("rev-parse", "HEAD")
    rejected = run_tool(tmp_path, "progress", "M0", "accept", "--all")
    assert rejected.returncode != 0 and "--manual" in rejected.stderr
    accepted = run_tool(
        tmp_path, "progress", "M0", "accept", "--all", "--manual", "proof.md"
    )
    assert accepted.returncode == 0, accepted.stderr
    assert (
        "通过。仅验证本地示例。"
        in (tmp_path / f"docs/verification/M0/{head}.md").read_text()
    )


def test_full_checks_isolate_network_and_summarize_diagnostics(
    tmp_path, verification_repo, monkeypatch
):
    monkeypatch.setenv("MKH_PRIVATE", "PRIVATE-CONTENT")
    (tmp_path / "test_example.py").write_text(
        "import os, socket, pytest\n"
        "def test_loopback():\n"
        "    if os.getenv('TARGET') != 'check-embedding-offline':\n"
        "        assert os.environ['HUB_TEST_ISOLATED'] == '1'\n"
        "        assert 'MKH_PRIVATE' not in os.environ\n"
        "        assert {name for _,name in socket.if_nameindex()} == {'lo'}\n"
        "        with socket.socket() as s: s.bind(('127.0.0.1', 0))\n"
        "@pytest.mark.parametrize('name',['PRIVATE-CONTENT'])\n"
        "def test_example(name): pytest.skip(name)\n"
    )
    makefile = tmp_path / "Makefile"
    makefile.write_text(makefile.read_text().replace('@"', '@TARGET="$@" "'))
    verification_repo("commit", "-am", "isolation probe")
    result = run_tool(tmp_path, "progress", "M0-02", "verify", "--all")
    assert result.returncode == 0, result.stderr
    report = result.stdout
    assert report.count("仅回环") == 3
    assert report.count("耗时") == report.count("最慢") == len(ci_targets())
    assert "test_loopback" in report and "跳过原因" in report
    assert "临时目录可用" in report and str(tmp_path) not in report
    assert "PRIVATE-CONTENT" not in report


def test_failed_run_keeps_only_a_safe_local_diagnostic(tmp_path, verification_repo):
    (tmp_path / "test_example.py").write_text(
        "def test_storage(): raise OSError(28, 'No space left on device PRIVATE-CONTENT')\n"
    )
    verification_repo("commit", "-am", "failed probe")
    failed = progress(tmp_path, "verify")
    assert failed.returncode != 0
    note = (tmp_path / ".git" / "last-check-failure.json").read_text()
    assert "PRIVATE-CONTENT" not in note and str(tmp_path) not in note
    data = json.loads(note)
    assert data["head"] == verification_repo("rev-parse", "HEAD")
    assert data["target"] == "check" and data["elapsed_seconds"] >= 0
    assert data["reason"] == "ENOSPC" and data["free_bytes"] >= 0
    assert verification_repo("status", "--porcelain") == ""


def test_review_check_can_be_reused_from_another_worktree_on_the_same_commit(
    tmp_path, tmp_path_factory, completed_milestone
):
    git = completed_milestone
    review = tmp_path_factory.mktemp("review") / "review worktree"
    git("worktree", "add", "--detach", str(review))
    head = git("rev-parse", "HEAD")
    verified = run_tool(review, "progress", "M0", "verify", "--all")
    assert verified.returncode == 0, verified.stderr
    assert verified.stderr.count("unstructured") == len(ci_targets())
    assert f"Verified-HEAD: {head}" in verified.stdout
    git("worktree", "remove", str(review))
    accepted = run_tool(tmp_path, "progress", "M0", "accept", "--all")
    assert accepted.returncode == 0, accepted.stderr
    assert "Reused milestone checks" in accepted.stderr
    assert "unstructured" not in accepted.stderr
    assert (
        tmp_path / "docs/verification/M0" / f"{head}.md"
    ).read_text() == verified.stdout


def test_milestone_receipt_invalidated_by_changed_review_inputs(
    tmp_path, tmp_path_factory, completed_milestone, monkeypatch
):
    git = completed_milestone
    manual = tmp_path_factory.mktemp("review") / "notes.md"
    manual.write_text("first")

    def check(*additional):
        result = run_tool(
            tmp_path,
            "progress",
            "M0",
            "verify",
            "--all",
            "--manual",
            str(manual),
            *additional,
        )
        assert result.returncode == 0, result.stderr
        return result.stderr

    assert "unstructured" in check()
    assert "unstructured" not in check()
    manual.write_text("private-observation")
    result = check()
    assert (
        "unstructured" in result
        and "Cannot reuse" in result
        and "observations" in result
    )
    assert "private-observation" not in result
    monkeypatch.setenv("MKH_TEST_ENV", "private-value")
    result = check()
    assert "unstructured" in result and "environment" in result
    assert "MKH_TEST_ENV" not in result and "private-value" not in result
    assert b"private-value" not in (tmp_path / ".git/verified-M0").read_bytes()
    git("commit", "--allow-empty", "-m", "change")
    result = check()
    assert "unstructured" in result and "commit" in result
    (tmp_path / ".git/verified-M0").write_bytes(b'{"private-value":1}\ncorrupt')
    result = check()
    assert (
        "unstructured" in result
        and "Cannot reuse" in result
        and "private-value" not in result
    )
    extra = run_tool(
        tmp_path,
        "progress",
        "M0",
        "accept",
        "--all",
        "--manual",
        str(manual),
        "--check",
        "check-missing",
    )
    assert extra.returncode != 0 and "check-missing" in extra.stderr
    assert "Reused milestone checks" not in extra.stderr
    assert git("status", "--porcelain") == ""


def test_scope_previews_only_selected_make_targets_and_uncovered_candidate_steps(
    tmp_path, verification_repo
):
    before = records(tmp_path)
    full = progress(tmp_path, "scope", "--all")
    assert full.returncode == 0, full.stderr
    assert "unstructured" not in full.stderr
    local, external, live = full.stdout.splitlines()
    assert local.split("　")[1].split("、") == ci_targets()
    assert "Optional isolation" not in external
    for gate in (
        "Dashboard contracts",
        "Chromium",
        "Clean wheel",
        "AC19 review",
        "Docker recovery",
    ):
        assert gate in external
    assert "真实客户端" in live
    assert "Optional isolation" in progress(tmp_path, "scope").stdout
    assert progress(tmp_path, "scope", "--dry-run").returncode != 0
    assert records(tmp_path) == before
