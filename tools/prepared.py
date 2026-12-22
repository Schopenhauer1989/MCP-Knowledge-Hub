import hashlib
import json
import os
import platform
import subprocess
import sys
from dataclasses import dataclass
from importlib import metadata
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
    verify_observations,
    versions,
)


def atomic_write(path: Path, content: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as stream:
        stream.write(content)
        stream.close()
        Path(stream.name).replace(path)


def environment(root: Path, targets: list[str], *, portable: bool) -> list[object]:
    env = {k: v for k, v in os.environ.items() if k not in {"_", "SHLVL", "OLDPWD"}}
    prefix = sys.prefix
    if portable:
        for name in ("PWD", "VIRTUAL_ENV", "PATH"):
            if name in env:
                env[name] = os.pathsep.join(
                    relative_env_path(entry, root)
                    for entry in env[name].split(os.pathsep)
                )
        prefix = relative_env_path(prefix, root)
    if (
        OFFLINE_CHECK in targets
        and (root / "src/mcp_knowledge_hub/infrastructure/model_files.py").exists()
    ):
        from mcp_knowledge_hub.infrastructure.model_files import MODELS

        for model in MODELS.values():
            if model.required(model.cache_path()):
                raise ValueError(f"invalid offline model cache: {model.key}")
    return [
        check_targets(targets),
        env,
        platform.platform(),
        prefix,
        os.path.realpath(sys.executable),
        sys.version,
        versions(root),
        subprocess.check_output(["uv", "--version"], text=True),
        subprocess.check_output(["make", "--version"], text=True),
    ]


def relative_env_path(entry: str, root: Path) -> str:
    if entry in (str(root), str(root / ".venv"), str(root / ".venv/bin")):
        return "<checkout>/" + str(Path(entry).relative_to(root))
    return entry


def milestone_inputs(
    root: Path, task: str, checks: list[str], notes: str, *, portable: bool = True
) -> str:
    packages = sorted((dist.name, dist.version) for dist in metadata.distributions())
    inputs = [task, notes, packages, environment(root, checks, portable=portable)]
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def seal(head: str, inputs: str, report: bytes) -> bytes:
    return hashlib.sha256(head.encode() + inputs.encode() + report).digest()


def verify_milestone(
    root: Path, task: str, head: str, checks: list[str], notes: str
) -> str:
    directory = Path(
        git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    )
    receipt = directory / f"verified-{task}"
    inputs = milestone_inputs(root, task, checks, notes)
    try:
        saved = receipt.read_bytes()
    except FileNotFoundError:
        saved = b""
    stamp, report = saved[:32], saved[32:]
    if stamp == seal(head, inputs, report) and verified_heads(report.decode()) == [
        head
    ]:
        print(f"Reused milestone checks for {head}", file=sys.stderr)
        return report.decode()
    draft = verify_observations(root, task, checks=checks, observations=notes)
    if clean_head(root) != head:
        raise ValueError("HEAD changed during milestone verification")
    if milestone_inputs(root, task, checks, notes) == inputs:
        data = draft.encode()
        atomic_write(receipt, seal(head, inputs, data) + data)
    else:
        print(
            "Verification environment changed, results will not be reused",
            file=sys.stderr,
        )
    return draft


@dataclass(frozen=True)
class PreparedCheck:
    root: Path
    task: str
    manual: Path
    targets: list[str]
    report: Path
    milestone_notes: str | None = None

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
        context = (
            milestone_inputs(
                self.root, self.task, self.targets, self.milestone_notes, portable=False
            )
            if self.milestone_notes is not None
            else environment(self.root, self.targets, portable=False)
        )
        inputs = [self.task, str(self.root), context]
        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode())
        for path in (
            self.manual,
            self.report.with_name("check.sh"),
            self.report.with_name("record.sh"),
        ):
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def trusted(self, head: str, inputs: str) -> bytes | None:
        try:
            report = self.report.read_bytes()
            receipt = self.receipt.read_bytes()
        except FileNotFoundError:
            return None
        if receipt == seal(head, inputs, report):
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
        if self.milestone_notes is not None:
            handoff = json.loads(self.report.with_name("handoff.json").read_bytes())
            if handoff["head"] != head:
                raise ValueError(
                    "Milestone HEAD changed. Review the combined changes and prepare again"
                )
            draft = verify_milestone(
                self.root, self.task, head, self.targets, self.milestone_notes
            )
        else:
            self.receipt.unlink(missing_ok=True)
            draft = verify(
                self.root, self.task, checks=self.targets, manual=self.manual
            )
        if self.inputs() != inputs or clean_head(self.root) != head:
            raise ValueError("verification inputs changed during checks")
        report = draft.encode()
        atomic_write(self.report, report)
        atomic_write(self.receipt, seal(head, inputs, report))

    def read(self, head: str) -> str:
        report = self.trusted(head, self.inputs())
        if report is None or verified_heads(report.decode()) != [head]:
            raise ValueError(
                "Verified-HEAD, report or check inputs changed. Run check.sh again"
            )
        return report.decode()

    def recorded(self, parent: str, changes: dict[Path, str], proof: Path) -> None:
        name = (
            f"{self.task}/{parent}.md"
            if self.milestone_notes is not None
            else f"{self.task}.md"
        )
        if proof != self.root / "docs/verification" / name:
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
            atomic_write(self.receipt, seal(head, inputs, report))
