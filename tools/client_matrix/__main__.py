import argparse
import os
import subprocess
import sys
from pathlib import Path

from pydantic import ValidationError

from . import EVIDENCE, GUIDE, REPORT, EvidenceError, Matrix, require
from .live import capture, digest, installed
from .replay import collect


def verify(matrix: Matrix, evidence: Path):
    manifest = Path("tools/candidate.sha256").read_text().splitlines()
    b = matrix.build
    for path, expected in (
        (f"dist/mcp_knowledge_hub-{b.version}-py3-none-any.whl", b.main),
        (
            f"dist/optional/mcp_knowledge_hub_agent-{b.version}-py3-none-any.whl",
            b.agent,
        ),
        (GUIDE, b.guide),
        (EVIDENCE, digest(evidence)),
    ):
        require(f"{expected}  {path}" in manifest, f"candidate mismatch for {path}")
    require(
        f"{digest(REPORT)}  {REPORT}" in manifest, f"candidate mismatch for {REPORT}"
    )
    require(digest(GUIDE) == b.guide, "guide mismatch")
    require(
        REPORT.read_text().startswith(
            f"# M6-08 · 真实客户端复测\n\n{matrix.markdown()}\n## 首轮实测归档\n"
        ),
        "report drift",
    )


def main():
    parser = argparse.ArgumentParser(description="AC19 Codex 客户端实测及离线审核")
    sub = parser.add_subparsers(required=True, dest="command")
    for name in ("verify", "report"):
        sub.add_parser(name).add_argument(
            "evidence", type=Path, nargs="?", default=EVIDENCE
        )
    for name in ("run", "collect"):
        p = sub.add_parser(name)
        p.add_argument("directory", type=Path)
        p.add_argument("--hub", type=Path, required=True)
        p.add_argument("--wheels", type=Path, required=True)
        if name == "run":
            p.add_argument(
                "--confirm-live",
                action="store_true",
                required=True,
                help="允许 Codex 使用公开样例执行真实调用",
            )
    args = parser.parse_args()
    if args.command in ("verify", "report"):
        matrix = Matrix.model_validate_json(args.evidence.read_bytes())
        if args.command == "report":
            print(matrix.markdown(), end="")
        else:
            verify(matrix, args.evidence)
            print("AC19 verified: 8 trials, 16 snapshots, 48 roots")
        return
    root = args.directory.resolve()
    hub = args.hub.absolute()
    for key in list(os.environ):
        if key.startswith("MKH__") or key in (
            "VIRTUAL_ENV",
            "PYTHONPATH",
            "PYTHONHOME",
            "HUB_MCP_TOKEN",
            "HUB_WORKSPACE",
        ):
            del os.environ[key]
    if args.command == "run":
        capture(root, hub, args.wheels)
    matrix = collect(root, hub)
    for field, value in installed(hub, args.wheels).items():
        require(getattr(matrix.build, field) == value, "build mismatch")
    print(matrix.model_dump_json(indent=2))


if __name__ == "__main__":
    try:
        main()
    except EvidenceError as exc:
        sys.exit(str(exc))
    except ValidationError as exc:
        sys.exit(f"Invalid client evidence ({exc.error_count()} errors)")
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(
            f"Client check failed ({type(exc).__name__}). Inspect the private trial directory."
        )
