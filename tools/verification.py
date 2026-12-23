import platform
import re
import subprocess
import tomllib
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory

from .candidate import GATES, MAKE_GATES
from .check_diagnostics import OFFLINE_CHECK as OFFLINE_CHECK
from .check_diagnostics import run_check
from .issue_tracker import tracker_text

OPTIONAL_INSTALL = "check-optional-install"
LOOPBACK_CHECKS = tuple(name for name in MAKE_GATES if name != OFFLINE_CHECK)
LOCAL_EXTRA_CHECKS = tuple(name for name in MAKE_GATES if name != "check")


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "--literal-pathspecs", *args], cwd=root, capture_output=True, text=True
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"git {args[0]} failed")
    return result.stdout.strip()


def current_head(root: Path) -> str:
    return git(root, "rev-parse", "--verify", "HEAD")


def verified_heads(markdown: str) -> list[str]:
    matches = re.findall(r"^Verified-HEAD:([^\n]*)$", tracker_text(markdown), re.M)
    return [head.strip() for head in matches]


def clean_head(root: Path) -> str:
    if not (root / ".git").exists():
        raise ValueError("verification requires a Git checkout")
    if git(root, "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("verification requires a clean checkout")
    return current_head(root)


def versions(root: Path) -> str:
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    groups = config.get("dependency-groups", {})
    requirements = config["project"]["dependencies"]
    if "dev" in groups:
        from packaging.dependency_groups import resolve_dependency_groups

        requirements.extend(resolve_dependency_groups(groups, "dev"))
    packages = []
    for requirement in requirements:
        match = re.match(r"[A-Za-z0-9._-]+", requirement)
        if not match:
            raise ValueError("cannot identify project dependency")
        name = match[0]
        try:
            packages.append(f"{name} {metadata.version(name)}")
        except metadata.PackageNotFoundError:
            raise ValueError(f"missing project dependency: {name}") from None
    return "，".join(packages)


def manual_section(task: str, path: Path | None) -> str:
    if path is None:
        return f"""## 人工验收

- 输入、脱敏配置和专项复现命令待填写。
- 对照 `uv run --locked python -m tools.progress {task} list` 记录逐项断言、实测结果与验收结论。
- 失败原因及处理结果待填写。
- 替身、未验证项和已知限制待填写。"""
    content = path.read_text(encoding="utf-8").rstrip("\n")
    if not content.strip() or verified_heads(content):
        raise ValueError("expected nonempty manual observations without Verified-HEAD")
    return content


def check_targets(checks: list[str]) -> list[str]:
    for target in checks:
        if not re.fullmatch(r"check-[a-z0-9]+(?:-[a-z0-9]+)*", target):
            raise ValueError(f"expected a check-* Make target: {target}")
    return list(dict.fromkeys(["check", *checks]))


def check_scope(checks: list[str]) -> str:
    targets = check_targets(checks)
    steps = {MAKE_GATES[t] for t in targets if t in MAKE_GATES}
    remaining = "、".join(gate for gate in GATES if gate not in steps)
    return (
        "本地 Make 目标　"
        + "、".join(targets)
        + "\n候选 CI 需另核对　"
        + remaining
        + "\n真实客户端与远端 Provider 以独立实测记录为准。"
    )


def report_title(task: str) -> str:
    return f"# {task} 验收记录"


def check_label(target: str) -> str:
    return f"- `make {target}` 通过。"


def verify(root: Path, task: str, *, checks: list[str], manual: Path | None) -> str:
    return verify_observations(
        root, task, checks=checks, observations=manual_section(task, manual)
    )


def verify_observations(
    root: Path,
    task: str,
    *,
    checks: list[str],
    observations: str,
) -> str:
    targets = check_targets(checks)
    head = clean_head(root)
    started = datetime.now(UTC).isoformat(timespec="seconds")
    dependencies = versions(root)
    uv = subprocess.run(
        ["uv", "--version"], cwd=root, capture_output=True, text=True, check=False
    )
    if uv.returncode:
        raise ValueError("cannot determine uv version")
    environment = f"{platform.system()} {platform.release()} {platform.machine()}，Python {platform.python_version()}"
    results = []
    git_dir = Path(git(root, "rev-parse", "--absolute-git-dir"))
    all_local = set(LOCAL_EXTRA_CHECKS) <= set(targets)
    with TemporaryDirectory() as directory:
        for target in targets:
            report = Path(directory) / f"{target}.xml"
            isolated = all_local and target in LOOPBACK_CHECKS
            details = run_check(
                root, target, report, isolated=isolated, head=head, git_dir=git_dir
            )
            if clean_head(root) != head:
                raise ValueError("HEAD changed during verification")
            results.append(f"{check_label(target)}{details}")
    summary = "\n".join(results)
    return f"""{report_title(task)}

Verified-HEAD: {head}

验证开始于 {started}。{environment}，{uv.stdout.strip()}。

{dependencies}。

## 自动检查

{check_scope(checks)}

{summary}

{observations}
"""
