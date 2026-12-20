unexport VIRTUAL_ENV VIRTUAL_ENV_PROMPT

.PHONY: check
check:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked pyright
	uv run --locked python examples/check_fixture.py
	uv run --locked pytest -m "not live"
