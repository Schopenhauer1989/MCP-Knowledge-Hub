import argparse
import shlex
from pathlib import Path

from .issue_tracker import COMMIT_LIST
from .verification import (
    check_label,
    check_targets,
    clean_head,
    current_head,
    git,
    manual_section,
    report_title,
    verified_heads,
)


def reviewed_head(root: Path, commits: str) -> str:
    head = clean_head(root)
    if not COMMIT_LIST.fullmatch(commits):
        raise ValueError("expected reviewed commit hashes")
    for commit in commits.split(","):
        revision = commit.strip()
        try:
            git(root, "merge-base", "--is-ancestor", revision, head)
        except ValueError:
            raise ValueError(
                f"{revision} is not a commit on the verified history"
            ) from None
    return head


def commit_acceptance(
    root: Path, task: str, head: str, paths: list[Path], proof: Path
) -> None:
    if current_head(root) != head or verified_heads(
        proof.read_text(encoding="utf-8")
    ) != [head]:
        raise ValueError("Verified-HEAD must match the current HEAD")
    relative = [str(path.relative_to(root)) for path in paths]
    output = str(proof.relative_to(root))
    git(root, "add", "--intent-to-add", "--", output)
    try:
        git(
            root,
            "commit",
            "--only",
            "-m",
            f"docs: record verified {task} acceptance",
            "--",
            *relative,
        )
    except BaseException:
        if current_head(root) == head:
            git(root, "reset", "-q", "--", output)
        raise


def prepare_hooks(root: Path, args: argparse.Namespace, evidence: str) -> None:
    directory = args.prepare.resolve()
    if directory.is_relative_to(root):
        raise ValueError("prepare worktree scripts outside the checkout")
    observations = manual_section(args.task, args.manual)
    targets = check_targets(args.checks)
    directory.mkdir(mode=0o700, parents=True)
    manual = directory / "observations.md"
    manual.write_text(observations + "\n", encoding="utf-8")
    report = directory / "report.md"
    command = ["uv", "run", "--locked", "python", "-m", "tools.progress", args.task]
    options = ["--manual", str(manual)]
    for target in targets[1:]:
        options.extend(["--check", target])
    check = shlex.join([*command, "verify", *options])
    record = [
        *command,
        "accept",
        *options,
        "--from-report",
        str(report),
        "--commits",
        args.commits,
        "--evidence",
        evidence,
    ]
    for name, numbers in (
        ("ticket", args.ticket_items),
        ("milestone", args.milestone_items),
    ):
        if numbers:
            record.extend([f"--{name}-items", ",".join(map(str, numbers))])
    (directory / "check.sh").write_text(
        f"set -eu\n{check} > {shlex.quote(str(report))}\n", encoding="utf-8"
    )
    (directory / "record.sh").write_text(
        f"set -eu\n{shlex.join(record)}\n", encoding="utf-8"
    )
    print(f"Prepared {directory / 'check.sh'} and {directory / 'record.sh'}")


def read_report(path: Path, task: str, manual: Path, checks: list[str]) -> str:
    report = path.read_text(encoding="utf-8")
    observations = manual_section(task, manual)
    if not report.startswith(report_title(task) + "\n") or not report.endswith(
        "\n\n" + observations + "\n"
    ):
        raise ValueError("report does not match the task and reviewed observations")
    summary = report.removesuffix(observations + "\n")
    for target in check_targets(checks):
        if f"\n{check_label(target)}" not in summary:
            raise ValueError(f"report missing make {target}")
    return report
