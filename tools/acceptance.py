import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from .issue_tracker import COMMIT_LIST
from .verification import (
    LOCAL_EXTRA_CHECKS,
    check_targets,
    clean_head,
    current_head,
    git,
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


def write_handoff(root: Path, directory: Path, ticket: str, head: str) -> Path:
    git_dir = Path(git(root, "rev-parse", "--absolute-git-dir"))
    marker = git_dir / "implement.json"
    state = json.loads(marker.read_bytes()) if marker.exists() else {}
    handoff = {
        "version": 1,
        "ticket": ticket,
        "task": str(root),
        "topic": git(root, "branch", "--show-current"),
        "target": state.get("target"),
        "head": head,
        "files": {
            name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
            for name in ("check.sh", "record.sh", "observations.md")
        },
    }
    path = directory / "handoff.json"
    content = (json.dumps(handoff, indent=2) + "\n").encode()
    path.write_bytes(content)
    key = hashlib.sha256(os.fsencode(path)).hexdigest()
    (git_dir / f"handoff-{key}").write_bytes(hashlib.sha256(content).digest())
    return path


def preflight_install(root: Path, commits: str, head: str) -> None:
    for commit in commits.split(","):
        paths = git(
            root,
            "diff-tree",
            "--root",
            "-r",
            "-m",
            "--no-commit-id",
            "--name-only",
            "--no-renames",
            commit.strip(),
            "--",
            "pyproject.toml",
            "uv.lock",
            "src",
            "agent",
        )
        if paths:
            result = subprocess.run(
                ["make", "check-base-install"], cwd=root, stdout=sys.stderr
            )
            if result.returncode:
                raise ValueError("make check-base-install failed before handoff")
            if clean_head(root) != head:
                raise ValueError("HEAD changed during install preflight")
            return


def prepare_hooks(
    root: Path,
    args: argparse.Namespace,
    head: str,
    observations: str,
    *,
    evidence: str | None = None,
) -> None:
    directory = args.prepare.resolve()
    if directory.is_relative_to(root):
        raise ValueError("prepare worktree scripts outside the checkout")
    targets = check_targets(args.checks)
    if evidence is not None:
        preflight_install(root, args.commits, head)
    directory.mkdir(mode=0o700, parents=True)
    manual = directory / "observations.md"
    manual.write_text(observations + "\n", encoding="utf-8")
    report = directory / "report.md"
    command = ["uv", "run", "--locked"]
    options = ["--manual", str(manual)] if args.manual else []
    if evidence is None:
        command.extend(["--extra", "zh", "--extra", "ja"])
        options.append("--all")
        targets = [t for t in targets if t not in LOCAL_EXTRA_CHECKS]
    command.extend(["python", "-m", "tools.progress", args.task])
    for target in targets[1:]:
        options.extend(["--check", target])
    check = shlex.join([*command, "verify", *options, "--prepared-report", str(report)])
    record = [*command, "accept", *options, "--from-report", str(report)]
    if evidence is not None:
        record.extend(["--commits", args.commits, "--evidence", evidence])
    for name, numbers in (
        ("ticket", args.ticket_items),
        ("milestone", args.milestone_items),
    ):
        if numbers:
            record.extend([f"--{name}-items", ",".join(map(str, numbers))])
    (directory / "check.sh").write_text(f"set -eu\n{check}\n", encoding="utf-8")
    (directory / "record.sh").write_text(
        f"set -eu\n{shlex.join(record)}\n", encoding="utf-8"
    )
    print(write_handoff(root, directory, args.task, head))
