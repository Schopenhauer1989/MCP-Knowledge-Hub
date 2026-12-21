unexport VIRTUAL_ENV VIRTUAL_ENV_PROMPT

junit = $(if $(JUNIT_XML),--junitxml="$(JUNIT_XML)")

.PHONY: check check-tokenizers check-embedding-offline
check:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked pyright
	uv run --locked python examples/check_fixture.py
	uv run --locked pytest $(junit) -m "not live"

check-tokenizers:
	uv run --locked --extra zh --extra ja pytest $(junit) -q --require-tokenizers tests/test_sparse.py

check-embedding-offline: namespace = unshare -Urn
check-embedding-offline: offline = $(namespace) env -i HOME="$$HOME" PATH="$$PATH" UV_OFFLINE=1 uv run --locked
check-embedding-offline:
	$(offline) knowledge-hub prepare-model --check
	$(offline) knowledge-hub prepare-model --model cross-encoder --check
	$(offline) python examples/check_embedding.py
	$(offline) pytest $(junit) -q --require-local-models -m "local_model or (ac04 and not live)"
