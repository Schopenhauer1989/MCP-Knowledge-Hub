import ast
import subprocess
import sys
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path

import pytest


def test_installed_packages_import_outside_checkout(tmp_path: Path):
    subprocess.run(
        [sys.executable, "-I", "-c", "from mcp_knowledge_hub import contracts, core"],
        cwd=tmp_path,
        check=True,
    )


@pytest.mark.parametrize(
    ("package", "source"),
    [
        ("contracts", "from .. import core"),
        ("contracts", "from mcp_knowledge_hub.core import rank"),
        ("contracts", "import mcp_knowledge_hub.plugins as plugins"),
        ("contracts", "from openai import Client"),
        ("core", "if False:\n    import fastapi"),
        ("core", "from mcp import Client"),
        ("core", "from ..agent import search"),
        ("core", "import mcp_knowledge_hub_agent"),
        ("core", "from hub_stage_fixture import Append"),
        ("core", "import os, chromadb"),
        ("core", "import ragas"),
        ("core", "from deepeval import metrics"),
        ("application", "from ..plugins.loaders import Loader"),
        ("application", "from mcp_knowledge_hub import interfaces as ui"),
        ("application", "import mcp_knowledge_hub.plugins.embedding"),
        ("application.jobs", "from ... import plugins"),
        ("application", "from chromadb import Collection"),
        ("application", "if TYPE_CHECKING:\n    import onnxruntime as ort"),
        ("", "import mcp_knowledge_hub.agent"),
    ],
)
def test_boundary_check_detects_forbidden_imports(package: str, source: str):
    assert forbidden_imports(package, source)


LAYERS = {
    "": set(),
    "contracts": {"contracts"},
    "core": {"core", "contracts"},
    "application": {
        "application",
        "contracts",
        "core",
        "infrastructure",
        "observability",
    },
}


def test_package_dependency_directions():
    root = Path(__file__).resolve().parents[1] / "src" / "mcp_knowledge_hub"
    files = [
        root / "__init__.py",
        *(path for layer in LAYERS if layer for path in (root / layer).rglob("*.py")),
    ]
    for path in files:
        package = ".".join(path.parent.relative_to(root).parts)
        violations = forbidden_imports(package, path.read_text(encoding="utf-8"))
        assert not violations, f"{path}: {violations}"


def imported_modules(package: str, source: str) -> Iterator[str]:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            if module == "mcp_knowledge_hub":
                for alias in node.names:
                    yield f"{module}.{alias.name}"
            else:
                yield module


def forbidden_imports(package: str, source: str) -> list[str]:
    root = "mcp_knowledge_hub"
    allowed_layers = LAYERS[package.partition(".")[0]]
    allowed_external = sys.stdlib_module_names | {"pydantic"}
    violations = []
    for module in imported_modules(f"{root}.{package}" if package else root, source):
        top, _, rest = module.partition(".")
        if top == root:
            if rest and rest.partition(".")[0] not in allowed_layers:
                violations.append(module)
        elif top not in allowed_external:
            violations.append(module)
    return violations


def test_installed_fixture_stays_unloaded_until_explicit_registration(tmp_path: Path):
    examples = Path(__file__).resolve().parents[1] / "examples"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import sys
from pathlib import Path
from mcp_knowledge_hub.bootstrap import Registry, resolve_config

examples = Path(sys.argv[1])
profile = examples / "config/test.yaml"
module = examples / "stage_fixture/plugins.yaml"
with Registry(resolve_config(profile, environ={})):
    assert "hub_stage_fixture" not in sys.modules
config = resolve_config(profile, modules=[module], environ={})
assert "hub_stage_fixture" not in sys.modules
with Registry(config):
    assert "hub_stage_fixture" in sys.modules
""",
            str(examples),
        ],
        cwd=tmp_path,
        check=True,
    )


@pytest.mark.parametrize("profile", ["demo", "local", "cloud", "test"])
def test_static_profile_resolution_keeps_model_plugins_and_sdks_unloaded(
    profile: str, tmp_path: Path
):
    config = Path(__file__).resolve().parents[1] / "examples/config" / f"{profile}.yaml"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import sys
from pathlib import Path
from mcp_knowledge_hub.bootstrap import resolve_config

profile = Path(sys.argv[1])
env = {"HUB_CHAT_KEY": "fixture"} if profile.stem == "cloud" else {}
resolve_config(profile, environ=env)
unexpected = {
    name for name in sys.modules
    if name.startswith("mcp_knowledge_hub.plugins.")
    or name in {"onnxruntime", "tokenizers", "numpy"}
}
assert not unexpected, (profile.name, sorted(unexpected))
""",
            str(config),
        ],
        cwd=tmp_path,
        check=True,
    )
