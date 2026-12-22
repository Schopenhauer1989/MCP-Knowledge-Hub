import json
import math
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from xml.etree import ElementTree

OFFLINE_CHECK = "check-embedding-offline"
CI_RUNNER = Path(__file__).with_name("ci-offline.sh")


def junit_details(cases: list[ElementTree.Element]) -> str:
    times = []
    reasons = Counter[str]()
    for case in cases:
        name = case.get("name", "").partition("[")[0]
        if not re.fullmatch(r"test_[a-zA-Z0-9_]{1,120}", name):
            name = "匿名用例"
        try:
            duration = float(case.get("time", "0"))
        except ValueError:
            raise ValueError("invalid JUnit duration") from None
        if not math.isfinite(duration) or duration < 0:
            raise ValueError("invalid JUnit duration")
        if (skip := case.find("skipped")) is None:
            times.append((duration, name))
            continue
        message = skip.get("message", "")
        if message == "requires the CI network namespace":
            reason = "未启用网络隔离"
        elif message.startswith("could not import "):
            reason = "缺少可选依赖"
        else:
            reason = "其他原因（原文省略）"
        reasons[reason] += 1
    details = ""
    if reasons:
        details += (
            " 跳过原因 "
            + "、".join(f"{k} {n}" for k, n in sorted(reasons.items()))
            + "。"
        )
    if times:
        details += (
            " 最慢用例 "
            + "、".join(
                f"`{name}` {seconds:.2f}s"
                for seconds, name in sorted(times, reverse=True)[:5]
            )
            + "。"
        )
    return details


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
    return summary + "。" + junit_details(cases)


def record_failure(git_dir: Path, **data: object) -> Path:
    path = git_dir / "last-check-failure.json"
    with NamedTemporaryFile(dir=git_dir, delete_on_close=False) as stream:
        stream.write(json.dumps(data).encode() + b"\n")
        stream.close()
        Path(stream.name).replace(path)
    return path


def run_check(
    root: Path, target: str, report: Path, *, isolated: bool, head: str, git_dir: Path
) -> str:
    command = ["make", target, f"JUNIT_XML={report}"]
    network = "模型断网检查" if target == OFFLINE_CHECK else "普通环境"
    if isolated:
        command = [
            "bash",
            str(CI_RUNNER),
            "--",
            "env",
            f"TMPDIR={report.parent.parent}",
            *command,
        ]
        network = "网络仅回环"
    directory = report.parent
    available = shutil.disk_usage(directory).free
    print(
        f"make {target}  TMPDIR={directory.parent}  free={available} bytes",
        file=sys.stderr,
    )
    started = monotonic()
    reason = "command_failed"
    with subprocess.Popen(
        command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    ) as proc:
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stderr.buffer.write(line)
            sys.stderr.flush()
            if b"No space left on device" in line or b"ENOSPC" in line:
                reason = "ENOSPC"
    elapsed = round(monotonic() - started, 3)
    free = shutil.disk_usage(directory).free
    diagnostic = (
        f"耗时 {elapsed:.3f}s，临时目录可用 {available // 2**20} → {free // 2**20} MiB"
    )
    try:
        if proc.returncode:
            raise ValueError(f"make {target} failed (exit {proc.returncode}, {reason})")
        reason = "invalid_junit"
        summary = junit_summary(report, target)
    except ValueError as error:
        try:
            failure = record_failure(
                git_dir,
                head=head,
                target=target,
                exit_code=proc.returncode,
                reason=reason,
                elapsed_seconds=elapsed,
                free_bytes=free,
            )
        except OSError:
            raise ValueError(f"{error}. {diagnostic}。无法写入本地诊断") from None
        raise ValueError(f"{error}. {diagnostic}。{failure}") from None
    return f"{summary} {network}，{diagnostic}。"
