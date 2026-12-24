unexport VIRTUAL_ENV VIRTUAL_ENV_PROMPT

junit = $(if $(JUNIT_XML),--junitxml="$(JUNIT_XML)")

.PHONY: check check-base-install check-optional-install check-tokenizers check-embedding-offline
check:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked pyright
	uv run --locked python examples/check_fixture.py
	uv run --locked pytest $(junit) -m "not live"

ifneq ($(wildcard tools/handbook/__main__.py),)
.PHONY: docs check-docs
check: check-docs

docs:
	uv run --locked python -m tools.handbook

check-docs:
	uv run --locked python -m tools.handbook --check-sources
endif

check-base-install:
	uv run --locked pytest $(junit) -q tests/test_cli.py::test_init_and_doctor_outside_checkout

check-optional-install:
	uv run --locked bash tools/check-optional-install.sh $(junit)

check-tokenizers:
	uv run --locked --extra zh --extra ja pytest $(junit) -q --require-tokenizers tests/test_sparse.py

check-embedding-offline: namespace = unshare -Urn
check-embedding-offline: offline = $(namespace) env -i HOME="$$HOME" PATH="$$PATH" UV_OFFLINE=1 uv run --locked
check-embedding-offline:
	$(offline) knowledge-hub prepare-model --check
	$(offline) knowledge-hub prepare-model --model cross-encoder --check
	$(offline) python examples/check_embedding.py
	$(offline) pytest $(junit) -q --require-local-models -m "local_model or (ac04 and not live)"

.PHONY: wheel
wheel:
	bash tools/build-wheel.sh
