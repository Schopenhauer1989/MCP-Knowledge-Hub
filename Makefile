unexport VIRTUAL_ENV VIRTUAL_ENV_PROMPT

junit = $(if $(JUNIT_XML),--junitxml="$(JUNIT_XML)")

.PHONY: check check-embedding-offline
check:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked pyright
	uv run --locked python examples/check_fixture.py
	uv run --locked pytest $(junit) -m "not live"

check-embedding-offline: namespace = unshare -Urn
check-embedding-offline: offline = $(namespace) env -i HOME="$$HOME" PATH="$$PATH" UV_OFFLINE=1 uv run --locked
check-embedding-offline:
	$(offline) knowledge-hub prepare-model --check
	$(offline) python examples/check_embedding.py
	$(offline) pytest $(junit) -q --require-local-models -m "local_model or (ac04 and not live)"
