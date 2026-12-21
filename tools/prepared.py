import hashlib
import json
import os
import platform
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from .issue_tracker import check_tracker
from .verification import (
    OFFLINE_CHECK,
    check_targets,
    clean_head,
    git,
    verified_heads,
    verify,
    versions,
)


def atomic_write(path: Path, content: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as stream:
        stream.write(content)
        stream.close()
        Path(stream.name).replace(path)


@dataclass(frozen=True)
class PreparedCheck:
    root: Path
    task: str
    manual: Path
    targets: list[str]
    report: Path

    def __post_init__(self) -> None:
        if (
            self.report.name != "report.md"
            or self.report.resolve() != self.report
            or self.report.is_relative_to(self.root)
            or self.manual != self.report.with_name("observations.md")
        ):
            raise ValueError("expected the external directory created by --prepare")

    @property
    def receipt(self) -> Path:
        directory = Path(git(self.root, "rev-parse", "--absolute-git-dir"))
        key = hashlib.sha256(os.fsencode(self.report)).hexdigest()
        return directory / f"verified-{key}"

    def inputs(self) -> str:
        env = {k: v for k, v in os.environ.items() if k not in {"_", "SHLVL", "OLDPWD"}}
        inputs = [
            self.task,
            str(self.root),
            check_targets(self.targets),
            env,
            platform.platform(),
            sys.prefix,
            os.path.realpath(sys.executable),
            sys.version,
            versions(self.root),
            subprocess.check_output(["uv", "--version"], text=True),
            subprocess.check_output(["make", "--version"], text=True),
        ]
        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode())
        for path in (
            self.manual,
            self.report.with_name("check.sh"),
            self.report.with_name("record.sh"),
        ):
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        if (
            OFFLINE_CHECK in self.targets
            and (
                self.root / "src/mcp_knowledge_hub/infrastructure/model_files.py"
            ).exists()
        ):
            from mcp_knowledge_hub.infrastructure.model_files import MODELS

            for model in MODELS.values():
                if model.required(model.cache_path()):
                    raise ValueError(f"invalid offline model cache: {model.key}")
        return digest.hexdigest()

    def seal(self, head: str, inputs: str, report: bytes) -> bytes:
        return hashlib.sha256(head.encode() + inputs.encode() + report).digest()

    def trusted(self, head: str, inputs: str) -> bytes | None:
        try:
            report = self.report.read_bytes()
            receipt = self.receipt.read_bytes()
        except FileNotFoundError:
            return None
        if receipt == self.seal(head, inputs, report):
            return report
        return None

    def run(self) -> None:
        head = clean_head(self.root)
        inputs = self.inputs()
        report = self.trusted(head, inputs)
        if report is not None:
            check_tracker(self.root)
            if clean_head(self.root) != head:
                raise ValueError("HEAD changed during tracker validation")
            print(f"Reused checks for {head}, tracker validated", file=sys.stderr)
            return
        self.receipt.unlink(missing_ok=True)
        draft = verify(self.root, self.task, checks=self.targets, manual=self.manual)
        if self.inputs() != inputs or clean_head(self.root) != head:
            raise ValueError("verification inputs changed during checks")
        report = draft.encode()
        atomic_write(self.report, report)
        atomic_write(self.receipt, self.seal(head, inputs, report))

    def read(self, head: str) -> str:
        report = self.trusted(head, self.inputs())
        if report is None or verified_heads(report.decode()) != [head]:
            raise ValueError(
                "Verified-HEAD, report or check inputs changed. Run check.sh again"
            )
        return report.decode()

    def recorded(self, parent: str, changes: dict[Path, str], proof: Path) -> None:
        if proof != self.root / "docs/verification" / f"{self.task}.md":
            return
        head = clean_head(self.root)
        if git(self.root, "show", "-s", "--format=%P", head) != parent:
            return
        diff = subprocess.check_output(
            ["git", "diff", "--raw", "-z", "--no-renames", parent, head], cwd=self.root
        ).split(b"\0")[:-1]
        if len(diff) != 2 * len(changes):
            return
        for meta, name in zip(diff[::2], diff[1::2], strict=True):
            path = self.root / os.fsdecode(name)
            expected = b":000000 100644" if path == proof else b":100644 100644"
            if (
                not meta.startswith(expected)
                or path not in changes
                or path.read_bytes() != changes[path].encode()
            ):
                return
        inputs = self.inputs()
        report = self.trusted(parent, inputs)
        if report is not None and report == changes[proof].encode():
            atomic_write(self.receipt, self.seal(head, inputs, report))
