import pytest


def pytest_itemcollected(item: pytest.Item) -> None:
    if item.get_closest_marker("local_model"):
        item.add_marker(pytest.mark.live)


@pytest.fixture
def ac03_markdown() -> str:
    return (
        "# 指南\r\n## Cafe\u0301\r\n中文🙂 日本語\r\n\r\n"
        "````md\r\n# code\r\n```\r\n````\r\n"
        "after\r\n### Deep\r\n## Next\r\n# End\r\n"
    )
