import os
import re
from collections.abc import Iterable
from pathlib import Path

from .verification import (
    LOCAL_EXTRA_CHECKS,
    OPTIONAL_INSTALL,
    check_label,
    git,
    manual_section,
    report_title,
    verified_heads,
)

EVIDENCE = Path("docs/verification")
MATRIX = Path("planning/acceptance-criteria.md")
PRE_OPTIONAL_INSTALL = {
    EVIDENCE / "M3/1fbd405fe5a74de046553a9546ca92f94563d4d7.md",
    EVIDENCE / "M4/91c25040655e08f8614b2eeedeab559e0ff5490a.md",
    EVIDENCE / "M5/168e85417cb1d267b8b92b85a1c9d285659376d4.md",
}


def records(root: Path, additions: Iterable[Path] = ()) -> list[Path]:
    directory = root / EVIDENCE
    paths = set(directory.glob("M*-review.md")) | set(directory.glob("M*/*.md"))
    paths.update(path for path in additions if path.is_relative_to(directory))
    result = []
    for path in sorted(paths):
        relative = path.relative_to(directory).as_posix()
        if re.fullmatch(r"M[0-9]+-review\.md", relative):
            if path.resolve() != path:
                raise ValueError(f"unsafe review path: {path}")
        elif re.fullmatch(r"M[0-9]+/[^/]+\.md", relative):
            if path.resolve() != path or not re.fullmatch(r"[0-9a-f]{40}", path.stem):
                raise ValueError(f"invalid milestone evidence path: {path}")
        else:
            continue
        result.append(path.relative_to(root))
    return result


def validate_report(path: Path, text: str) -> None:
    if path.parent == EVIDENCE:
        return
    if (
        not text.startswith(report_title(path.parent.name) + "\n")
        or verified_heads(text) != [path.stem]
        or not all(
            check_label(target) in text
            for target in ("check", *LOCAL_EXTRA_CHECKS)
            if target != OPTIONAL_INSTALL or path not in PRE_OPTIONAL_INSTALL
        )
    ):
        raise ValueError(
            f"{path}: expected matching Verified-HEAD and all local suites"
        )


def observations(
    root: Path, milestone: str, rows: list[dict[str, str]], manual: Path | None
) -> str:
    review = EVIDENCE / f"{milestone}-review.md"
    links = [(row["id"], Path(row["evidence"])) for row in rows]
    if review in records(root):
        if not (root / review).read_text(encoding="utf-8").strip():
            raise ValueError(f"empty review: {review}")
        links.append(("复审补充验证", review))
    elif not manual:
        raise ValueError("provide reviewed integration observations with --manual")
    lines = ["## 集成验收", "", "本次验收覆盖以下工单及集成修复。", ""]
    for name, target in links:
        lines.append(f"- [{name}]({os.path.relpath(target, EVIDENCE / milestone)})")
    if (root / MATRIX).is_file():
        lines.extend(
            [
                "",
                f"发行条件另见[验收矩阵]({os.path.relpath(MATRIX, EVIDENCE / milestone)})。",
            ]
        )
    if manual:
        lines.extend(["", manual_section(milestone, manual)])
    return "\n".join(lines)


def summary_lines(root: Path, milestone: str) -> Iterable[str]:
    reports = [path for path in records(root) if path.parent == EVIDENCE / milestone]
    if not reports:
        yield "里程碑待验收"
    for path in reports:
        validate_report(path, (root / path).read_text(encoding="utf-8"))
        yield f"里程碑验收版本 {path.stem[:12]}  {path}"
    review = EVIDENCE / f"{milestone}-review.md"
    if (root / review).is_file():
        yield f"复审补充验证  {review}"
    matrix = root / MATRIX
    if matrix.is_file():
        yield f"发行条件另见 {MATRIX}"
        for line in matrix.read_text(encoding="utf-8").splitlines():
            if line.startswith("**完整首版缺口**"):
                yield re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", line.replace("**", ""))


def other_acceptances(root: Path, wanted: set[str]) -> Iterable[str]:
    if not (root / ".git").exists():
        return
    try:
        current = git(root, "rev-parse", "--verify", "HEAD")
        worktrees = git(root, "worktree", "list", "--porcelain")
    except (OSError, ValueError):
        return
    paths = [str(EVIDENCE / name) for name in sorted(wanted)]
    for entry in worktrees.split("\n\n"):
        match = re.search(r"^HEAD ([0-9a-f]{40})$", entry, re.M)
        if not match or (tip := match[1]) == current:
            continue
        branch = re.search(r"^branch refs/heads/(.+)$", entry, re.M)
        label = branch[1] if branch else tip[:12]
        try:
            added = git(
                root,
                "diff",
                "--no-renames",
                "--name-only",
                "--diff-filter=A",
                current,
                tip,
                "--",
                *paths,
            )
        except ValueError:
            continue
        for name in added.splitlines():
            path = Path(name)
            if path.parent.name not in wanted or not re.fullmatch(
                r"[0-9a-f]{40}\.md", path.name
            ):
                continue
            try:
                validate_report(path, git(root, "show", f"{tip}:{name}"))
                git(root, "merge-base", "--is-ancestor", path.stem, tip)
            except ValueError:
                continue
            yield f"其他工作区 {label} 有当前提交未包含的 {path.parent.name} 验收记录  {name}"
