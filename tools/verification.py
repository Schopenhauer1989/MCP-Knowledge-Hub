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


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if result.returncode:
        raise ValueError("cannot inspect verification checkout")
    return result.stdout.strip()


def current_head(root: Path) -> str:
    return git(root, "rev-parse", "--verify", "HEAD")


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
    if root.tag != "testsuites" or len(suite.findall("testcase")) != total:
        raise ValueError(f"make {target}: inconsistent JUnit XML")
    if failed or errors or not 0 <= skipped < total:
        raise ValueError(f"make {target}: failed or empty test suite")
    return f"{total - skipped} passed, {skipped} skipped"


def verify(root: Path, task: str, *, offline: bool) -> str:
    head = clean_head(root)
    started = datetime.now(UTC).isoformat(timespec="seconds")
    dependencies = versions(root)
    uv = subprocess.run(
        ["uv", "--version"], cwd=root, capture_output=True, text=True, check=False
    )
    if uv.returncode:
        raise ValueError("cannot determine uv version")
    environment = f"{platform.system()} {platform.release()} {platform.machine()}，Python {platform.python_version()}"
    targets = ["check"]
    if offline:
        targets.append("check-embedding-offline")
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
            results.append(f"- `make {target}` 通过。{junit_summary(report, target)}。")
    checks = "\n".join(results)
    return f"""# {task} 验收记录

Verified-HEAD: {head}

验证开始于 {started}。{environment}，{uv.stdout.strip()}。

{dependencies}。

## 自动检查

{checks}

## 人工验收

- 输入、脱敏配置和专项复现命令待填写。
- 对照 `uv run --locked python -m tools.progress {task} list` 记录逐项断言、实测结果与验收结论。
- 失败原因及处理结果待填写。
- 替身、未验证项和已知限制待填写。
"""
