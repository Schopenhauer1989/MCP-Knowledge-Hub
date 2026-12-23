import json
import math
import os
import platform
import re
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time_ns

from mcp_knowledge_hub.contracts import TraceEvent
from mcp_knowledge_hub.infrastructure.model_files import MODELS
from mcp_knowledge_hub.observability.history import TraceHistory

STAGES = frozenset(
    "root batch document dense bm25 context fusion rerank agent decision ingest load parse split encode publish".split()
)
KINDS = frozenset(
    "start success degraded failed cancelled timeout published partial skipped incomplete".split()
)


def event_summary(event: TraceEvent):
    duration = event.duration_ms
    route = event.bm25 or event.dense
    return {
        "stage": event.stage if event.stage in STAGES else "other",
        "kind": event.kind if event.kind in KINDS else "other",
        "duration_ms": round(duration, 3)
        if duration is not None and math.isfinite(duration)
        else None,
        "code": event.error.code if event.error else None,
        "candidates": route.candidate_count if route else None,
    }


def summaries(tmp: Path):
    count = 0
    for path in tmp.rglob("traces.sqlite3"):
        if (
            not path.is_file()
            or path.is_symlink()
            or not path.resolve().is_relative_to(tmp.resolve())
        ):
            continue
        try:
            traces = TraceHistory(path.parent).query(limit=5)
        except Exception:
            continue
        for trace in traces:
            yield {
                "root": trace.trace_id
                if re.fullmatch("[a-f0-9]{32}", trace.trace_id)
                else None,
                "status": trace.status if trace.status in KINDS else "other",
                "events": [event_summary(e) for e in trace.events[-32:]],
            }
            count += 1
            if count == 10:
                return


def save_failure(root: Path, tmp: Path | None, name: str, when: str, local_model: bool):
    if not (root / ".git").exists():
        return

    def git(*args):
        return subprocess.check_output(
            ["git", *args], cwd=root, text=True, stderr=subprocess.DEVNULL, timeout=3
        ).strip()

    directory = Path(git("rev-parse", "--absolute-git-dir")) / "test-failures"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink():
        return
    test = name.partition("[")[0]
    try:
        head = git("rev-parse", "--verify", "HEAD")
    except subprocess.CalledProcessError:
        head = None
    note = {
        "test": test
        if re.fullmatch(r"test_[a-zA-Z0-9_]{1,120}", test)
        else "anonymous",
        "phase": when,
        "head": head,
        "python": platform.python_version(),
        "platform": platform.system(),
        "loopback_only": os.getenv("HUB_TEST_ISOLATED") == "1",
        "default_models_present": {
            m.key: all((m.cache_path() / f.name).is_file() for f in m.files)
            for m in MODELS.values()
        }
        if local_model
        else {},
        "traces": list(summaries(tmp)) if tmp else [],
    }
    with NamedTemporaryFile(dir=directory, mode="w", delete_on_close=False) as output:
        json.dump(note, output, allow_nan=False)
        output.close()
        Path(output.name).replace(
            directory / f"{time_ns()}-{Path(output.name).name}.json"
        )
    for path in sorted(directory.glob("*.json"))[:-20]:
        path.unlink(missing_ok=True)
