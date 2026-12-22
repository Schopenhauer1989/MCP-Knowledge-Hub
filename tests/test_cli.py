import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.redaction import SENTINEL, assert_redacted

ROOT = Path(__file__).resolve().parents[1]


def install_wheel(python: Path, source: Path):
    dest = python.parent.parent / "wheels" / source.name
    subprocess.run(
        ["uv", "build", "--offline", "--wheel", "--out-dir", dest, source], check=True
    )
    (wheel,) = dest.glob("*.whl")
    subprocess.run(
        ["uv", "pip", "install", "--offline", "--no-deps", "--python", python, wheel],
        check=True,
    )


@pytest.fixture
def installed(tmp_path: Path) -> Path:
    env = tmp_path / "venv"
    subprocess.run(
        [
            "uv",
            "sync",
            "--offline",
            "--locked",
            "--no-dev",
            "--no-install-project",
            "--python",
            sys.executable,
        ],
        cwd=ROOT,
        env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(env)},
        check=True,
    )
    scripts = env / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    install_wheel(python, ROOT)
    return scripts / ("knowledge-hub.exe" if os.name == "nt" else "knowledge-hub")


def invoke(
    cli: Path,
    workspace: Path,
    *args: str,
    status: int = 0,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    result = subprocess.run(
        [cli, *args],
        cwd=workspace,
        env={"HOME": str(workspace), "PYTHONNOUSERSITE": "1", **(env or {})},
        text=True,
        capture_output=True,
    )
    assert_redacted(result.stdout, result.stderr)
    assert result.returncode == status, result
    return json.loads(result.stdout)


def test_init_and_doctor_outside_checkout(installed: Path, tmp_path: Path):
    assert not tmp_path.resolve().is_relative_to(ROOT)
    subprocess.run(
        [
            installed.with_name("python" + installed.suffix),
            "-I",
            "-c",
            """
import sys
from importlib.util import find_spec
from pathlib import Path
import mcp_knowledge_hub

assert Path(mcp_knowledge_hub.__file__).is_relative_to(sys.prefix)
for name in ("mcp_knowledge_hub.agent", "mcp_knowledge_hub_agent", "agents", "openai", "azure", "hub_stage_fixture"):
    assert find_spec(name) is None, name
""",
        ],
        cwd=tmp_path,
        check=True,
    )
    invoke(installed, tmp_path, "init")
    config = tmp_path / "config.yaml"
    original = config.read_bytes()
    report = invoke(installed, tmp_path, "doctor")
    assert report["sources"] == ["config.yaml"]
    assert report["plugins"] == []
    assert report["credentials"] == {}
    assert report["profile"] == "local"
    invoke(installed, tmp_path, "init", status=2)
    assert config.read_bytes() == original


def test_doctor_checks_active_credentials_and_overrides(
    installed: Path, tmp_path: Path
):
    invoke(installed, tmp_path, "init")
    override = {"MKH__PROVIDERS__EMBEDDING__FIXED__API_KEY_ENV": "FIXTURE_KEY"}
    missing = invoke(installed, tmp_path, "doctor", status=2, env=override)
    assert missing["path"] == "providers.embedding.fixed.api_key_env"
    assert "missing credential in FIXTURE_KEY" in missing["error"]
    report = invoke(
        installed, tmp_path, "doctor", env={**override, "FIXTURE_KEY": SENTINEL}
    )
    assert report["credentials"] == {"FIXTURE_KEY": "present"}
    assert report["sources"] == ["config.yaml", *override]


FIXTURE = ROOT / "examples/stage_fixture"


@pytest.fixture
def with_plugin(installed: Path, tmp_path: Path) -> Path:
    install_wheel(installed.with_name("python" + installed.suffix), FIXTURE)
    invoke(installed, tmp_path, "init")
    return installed


def enable(
    workspace: Path, implementation: str = "Append", *, version: str | None = None
):
    module = yaml.safe_load((FIXTURE / "plugins.yaml").read_text(encoding="utf-8"))
    plugin = module["plugins"][0]
    plugin["implementation"] = f"hub_stage_fixture.{implementation}"
    plugin["params"]["model"] = "upper"
    if version:
        plugin["version"] = version
    with (workspace / "config.yaml").open("a", encoding="utf-8") as stream:
        yaml.safe_dump(module, stream)


def test_doctor_reports_only_enabled_stage_capabilities(
    with_plugin: Path, tmp_path: Path
):
    assert invoke(with_plugin, tmp_path, "doctor")["plugins"] == []
    enable(tmp_path)
    assert invoke(with_plugin, tmp_path, "doctor")["plugins"] == [
        {
            "category": "transform",
            "name": "append",
            "version": "1.0",
            "capabilities": ["uppercase"],
        }
    ]


def records(workspace: Path, trace_id: str):
    assert trace_id
    raw = (workspace / "events.jsonl").read_text(encoding="utf-8")
    assert_redacted(raw, sentinels=(SENTINEL, "aBc", "ABC!"))
    return [
        row for row in map(json.loads, raw.splitlines()) if row["trace_id"] == trace_id
    ]


def test_stage_output_and_trace_match_doctor(with_plugin: Path, tmp_path: Path):
    enable(tmp_path)
    report = invoke(with_plugin, tmp_path, "doctor")
    result = invoke(with_plugin, tmp_path, "run", "aBc")
    assert result["fields"] == {"text": "ABC!"}
    root, start, end, terminal = records(tmp_path, result["trace_id"])
    assert root["kind"] == start["kind"] == "start"
    assert end["kind"] == terminal["kind"] == "success"
    assert terminal["span_id"] == root["span_id"] == end["parent_span_id"]
    assert end["stage"] == report["plugins"][0]["name"]
    assert end["component_version"] == report["plugins"][0]["version"]
    assert terminal["config_fingerprint"] == report["fingerprint"]


def test_failure_identifies_stage_and_root(with_plugin: Path, tmp_path: Path):
    enable(tmp_path, "Broken")
    result = invoke(with_plugin, tmp_path, "run", "aBc", status=1)
    root, _, end, terminal = records(tmp_path, result["trace_id"])
    report = invoke(with_plugin, tmp_path, "doctor")
    assert end["component_version"] == report["plugins"][0]["version"]
    assert terminal["config_fingerprint"] == report["fingerprint"]
    assert end["kind"] == terminal["kind"] == "failed"
    assert end["parent_span_id"] == terminal["span_id"]
    assert (
        end["error"]
        == result
        == {
            "trace_id": root["trace_id"],
            "stage": "append",
            "code": "STAGE_FAILED",
            "safe_message": "stage execution failed",
            "retryable": False,
        }
    )


@pytest.mark.parametrize(("implementation", "status"), [("Append", 0), ("Broken", 1)])
def test_observation_modes_preserve_business_result(
    with_plugin: Path, tmp_path: Path, implementation: str, status: int
):
    enable(tmp_path, implementation)
    expected = invoke(with_plugin, tmp_path, "run", "aBc", status=status)
    events = tmp_path / "events.jsonl"
    before = events.read_bytes()
    disabled = invoke(
        with_plugin,
        tmp_path,
        "run",
        "aBc",
        status=status,
        env={"MKH__FEATURES__OBSERVABILITY": "false"},
    )
    original_id = expected.pop("trace_id")
    assert disabled.pop("trace_id") != original_id
    assert disabled == expected
    assert events.read_bytes() == before

    python = with_plugin.with_name("python" + with_plugin.suffix)
    result = subprocess.run(
        [
            python,
            "-I",
            "-c",
            f"""
from mcp_knowledge_hub.interfaces.cli import main

def broken(event):
    raise RuntimeError({SENTINEL!r})

raise SystemExit(main(subscribers=(broken,)))
""",
            "run",
            "aBc",
        ],
        env={"HOME": str(tmp_path)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert_redacted(result.stdout, result.stderr)
    assert result.returncode == status, result
    assert "trace subscriber failed" in result.stderr
    actual = json.loads(result.stdout)
    trace_id = actual.pop("trace_id")
    assert trace_id != original_id
    assert actual == expected
    terminal = records(tmp_path, trace_id)[-1]
    assert terminal["incomplete"]
    assert terminal["kind"] == ("failed" if status else "success")


def test_run_requires_an_enabled_stage(installed: Path, tmp_path: Path):
    invoke(installed, tmp_path, "init")
    error = invoke(installed, tmp_path, "run", "aBc", status=2)
    assert error["path"] == "plugins"
    assert not (tmp_path / "events.jsonl").exists()


@pytest.mark.parametrize("args", [("doctor",), ("run", "aBc")])
def test_memory_backend_never_falls_back_to_disk(
    with_plugin: Path, tmp_path: Path, args: tuple[str, ...]
):
    enable(tmp_path)
    error = invoke(
        with_plugin,
        tmp_path,
        *args,
        status=2,
        env={"MKH__OBSERVABILITY__BACKEND": "memory"},
    )
    assert error["path"] == "observability.backend"
    assert not (tmp_path / "events.jsonl").exists()


@pytest.mark.parametrize("version", ["1.0.0-rc.1", "1.0.0rc1", SENTINEL])
def test_stage_version_has_one_safe_representation(
    with_plugin: Path, tmp_path: Path, version: str
):
    enable(tmp_path, version=version)
    report = invoke(with_plugin, tmp_path, "doctor")
    result = invoke(with_plugin, tmp_path, "run", "aBc")
    _, start, end, _ = records(tmp_path, result["trace_id"])
    assert (
        start["component_version"]
        == end["component_version"]
        == report["plugins"][0]["version"]
    )
    if version != SENTINEL:
        assert end["component_version"] == version
