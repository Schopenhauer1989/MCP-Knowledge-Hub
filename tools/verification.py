import platform
import re
import subprocess
import sys
import tomllib
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from .issue_tracker import tracker_text

OFFLINE_CHECK = "check-embedding-offline"
CI_EXTRA_CHECKS = ("check-tokenizers", OFFLINE_CHECK)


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
    requirements = config["project"]["dependencies"] + config.get(
        "dependency-groups", {}
    ).get("dev", [])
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


def junit_summary(report: Path, target: str) -> str:
    try:
        root = ElementTree.parse(report).getroot()
        (suite,) = root.findall("testsuite")
        total, skipped, failed, errors = (
            int(suite.attrib[key]) for key in ("tests", "skipped", "failures", "errors")
        )
    except (OSError, ElementTree.ParseError, ValueError, KeyError):
        raise ValueError(f"make {target}: missing or invalid JUnit XML") from None
    cases = suite.findall("testcase")
    if (
        root.tag != "testsuites"
        or len(cases) != total
        or len(suite.findall("testcase/skipped")) != skipped
    ):
        raise ValueError(f"make {target}: inconsistent JUnit XML")
    if (
        failed
        or errors
        or suite.find("testcase/failure") is not None
        or suite.find("testcase/error") is not None
        or not 0 <= skipped < total
    ):
        raise ValueError(f"make {target}: failed or empty test suite")
    summary = f"{total - skipped} passed, {skipped} skipped"
    dependencies = []
    for prop in suite.findall("properties/property[@name='dependency']"):
        value = prop.get("value", "")
        if not re.fullmatch(r"[A-Za-z0-9._-]+ [0-9][A-Za-z0-9.+!-]*", value):
            raise ValueError(f"make {target}: invalid dependency version")
        dependencies.append(value)
    if dependencies:
        summary += "。" + "，".join(dependencies)
    for prop in suite.findall("properties/property[@name='rerank']"):
        value = prop.get("value", "")
        if not re.fullmatch(
            r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+@[a-f0-9]{40} batch_size=[1-9][0-9]* "
            r"duration_ms=[0-9]+[.][0-9]{2} output=[0-9a-f]{64}(?:,[0-9a-f]{64})*",
            value,
        ):
            raise ValueError(f"make {target}: invalid rerank observation")
        summary += f"。重排 `{value}`"
    return summary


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
    with TemporaryDirectory() as directory:
        for target in targets:
            report = Path(directory) / f"{target}.xml"
            result = subprocess.run(
                ["make", target, f"JUNIT_XML={report}"],
                cwd=root,
                stdout=sys.stderr,
            )
            if result.returncode:
                raise ValueError(f"make {target} failed (exit {result.returncode})")
            if clean_head(root) != head:
                raise ValueError("HEAD changed during verification")
            results.append(f"{check_label(target)}{junit_summary(report, target)}。")
    summary = "\n".join(results)
    return f"""{report_title(task)}

Verified-HEAD: {head}

验证开始于 {started}。{environment}，{uv.stdout.strip()}。

{dependencies}。

## 自动检查

{summary}

{observations}
"""
