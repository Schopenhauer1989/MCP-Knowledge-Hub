from pathlib import Path

import pytest

PROFILES = Path(__file__).resolve().parents[1] / "examples/config"
LOCAL = pytest.param(PROFILES / "local.yaml", id="local", marks=pytest.mark.local_model)


@pytest.fixture(params=[LOCAL])
def local_model(request: pytest.FixtureRequest) -> Path:
    return request.param


@pytest.fixture(params=[pytest.param(PROFILES / "test.yaml", id="test"), LOCAL])
def embedding_profile(request: pytest.FixtureRequest) -> Path:
    return request.param


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--require-local-models",
        action="store_true",
        help="Require the selection to contain all collected local model cases",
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


@pytest.hookimpl(wrapper=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]):
    required = {item.nodeid for item in items if item.get_closest_marker("local_model")}
    yield
    if config.getoption("--require-local-models"):
        if not required:
            raise pytest.UsageError("No local model tests collected")
        missing = required.difference(item.nodeid for item in items)
        if missing:
            raise pytest.UsageError(
                "Missing local model cases: " + ", ".join(sorted(missing))
            )


@pytest.fixture
def ac03_markdown() -> str:
    return (
        "# 指南\r\n## Cafe\u0301\r\n中文🙂 日本語\r\n\r\n"
        "````md\r\n# code\r\n```\r\n````\r\n"
        "after\r\n### Deep\r\n## Next\r\n# End\r\n"
    )
