unexport VIRTUAL_ENV VIRTUAL_ENV_PROMPT

.PHONY: check check-embedding-offline
check:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked pyright
	uv run --locked python examples/check_fixture.py
	uv run --locked pytest -m "not live"

check-embedding-offline: offline = unshare -Urn env -i HOME="$$HOME" PATH="$$PATH" UV_OFFLINE=1 uv run --locked
check-embedding-offline:
	$(offline) knowledge-hub prepare-model --check
	$(offline) python examples/check_embedding.py
	$(offline) pytest -q -m "local_model or (ac04 and not live)"
