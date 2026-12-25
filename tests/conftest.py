import os
import subprocess
import sys
from pathlib import Path

import pytest

PROFILES = Path(__file__).resolve().parents[1] / "examples/config"
LOCAL = pytest.param(PROFILES / "local.yaml", id="local", marks=pytest.mark.local_model)


@pytest.fixture(autouse=True)
def isolate_profiles(monkeypatch, request):
    if not request.node.get_closest_marker("remote"):
        for key in tuple(os.environ):
            if key.startswith("MKH__"):
                monkeypatch.delenv(key)


@pytest.fixture(params=[LOCAL])
def local_model(request: pytest.FixtureRequest) -> Path:
    return request.param


@pytest.fixture(params=[pytest.param(PROFILES / "test.yaml", id="test"), LOCAL])
def embedding_profile(request: pytest.FixtureRequest) -> Path:
    return request.param


@pytest.fixture
def corpus_config():
    from mcp_knowledge_hub.bootstrap import resolve_config

    return resolve_config(
        PROFILES / "test.yaml",
        environ={},
        cli={
            "profile": "local",
            "retrieval": {
                "routes": [{"provider": "bm25", "top_k": 30, "timeout_ms": 3000}]
            },
        },
    )


@pytest.fixture
def stub_cross_encoder(monkeypatch):
    from contextlib import nullcontext

    from mcp_knowledge_hub.plugins import cross_encoder

    def install(score):
        monkeypatch.setattr(cross_encoder, "load", lambda cache: nullcontext(score))

    return install


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--require-local-models",
        action="store_true",
        help="Require the selection to contain all collected local model cases",
    )
    parser.addoption(
        "--require-tokenizers",
        action="store_true",
        help="Require all tokenizer contracts to run without skips",
    )


def pytest_itemcollected(item: pytest.Item) -> None:
    local = item.get_closest_marker("local_model")
    remote = item.get_closest_marker("remote")
    if local and remote:
        raise pytest.UsageError(
            f"{item.nodeid}: conflicting local_model and remote markers"
        )
    if local or remote:
        item.add_marker(pytest.mark.live)
    elif item.get_closest_marker("live"):
        raise pytest.UsageError(
            f"{item.nodeid}: use the local_model fixture or mark remote"
        )


REQUIRED_CASES = (
    ("--require-local-models", "local_model", "local model"),
    ("--require-tokenizers", "tokenizer_contract", "tokenizer contract"),
)


@pytest.hookimpl(wrapper=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]):
    required = {}
    for option, marker, label in REQUIRED_CASES:
        if config.getoption(option):
            required[label] = {
                item.nodeid for item in items if item.get_closest_marker(marker)
            }
    yield
    for label, cases in required.items():
        if not cases:
            raise pytest.UsageError(f"No {label} tests collected")
        missing = cases.difference(item.nodeid for item in items)
        if missing:
            raise pytest.UsageError(
                f"Missing {label} cases: " + ", ".join(sorted(missing))
            )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item):
    report: pytest.TestReport = yield
    if report.skipped:
        for option, marker, label in REQUIRED_CASES:
            if item.config.getoption(option) and item.get_closest_marker(marker):
                report.outcome = "failed"
                report.longrepr = (
                    f"{item.nodeid}: required {label} skipped: {report.longrepr}"
                )
                break
    if report.failed:
        try:
            from tests.failure_evidence import save_failure

            save_failure(
                item.config.rootpath,
                getattr(item, "funcargs", {}).get("tmp_path"),
                item.name,
                report.when,
                item.get_closest_marker("local_model") is not None,
            )
        except Exception:
            report.sections.append(
                ("Failure diagnostics", "Local failure snapshot unavailable")
            )
    return report


@pytest.fixture
def ac03_markdown() -> str:
    return (
        "# 指南\r\n## Cafe\u0301\r\n中文🙂 日本語\r\n\r\n"
        "````md\r\n# code\r\n```\r\n````\r\n"
        "after\r\n### Deep\r\n## Next\r\n# End\r\n"
    )


@pytest.fixture(
    params=[
        ("upsert", "success"),
        ("sparse", "success"),
        ("publish", "start"),
        ("publish", "success"),
    ]
)
def crash_import(request, tmp_path):
    stage, kind = request.param

    def launch():
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.path.insert(0, sys.argv[1]); from tests.test_recovery import crash_ingest; crash_ingest(*sys.argv[2:])",
                str(Path(__file__).resolve().parents[1]),
                stage,
                kind,
            ],
            cwd=tmp_path,
            text=True,
            capture_output=True,
            timeout=30,
        )
        assert child.returncode == 71, child.stderr
        run, generation = child.stdout.split()
        return run, generation, stage, kind

    return launch
