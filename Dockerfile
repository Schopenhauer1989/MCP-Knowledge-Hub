FROM ghcr.io/astral-sh/uv:0.12.1 AS uv
FROM node:22-bookworm-slim AS node
FROM python:3.13-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/
COPY --from=node /usr/local/bin/node /usr/local/bin/
COPY --from=node /usr/local/lib/node_modules/corepack /usr/local/lib/node_modules/corepack
RUN node /usr/local/lib/node_modules/corepack/dist/corepack.js enable --install-directory /usr/local/bin pnpm
WORKDIR /build
ENV UV_PROJECT_ENVIRONMENT=/opt/hub UV_NO_DEV=1
COPY pyproject.toml uv.lock ./
COPY agent/pyproject.toml agent/
COPY examples/stage_fixture/pyproject.toml examples/stage_fixture/
RUN uv sync --locked --no-install-project
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/
RUN pnpm --dir frontend install --frozen-lockfile
COPY . .
RUN bash tools/build-wheel.sh && sha256sum dist/*.whl > /opt/hub/wheel.sha256 && uv pip install --python /opt/hub/bin/python --reinstall --no-deps dist/*.whl

FROM python:3.13-slim-bookworm
ARG HUB_UID=1000
RUN useradd --uid "$HUB_UID" --create-home hub && install -d -o hub -g hub /data
COPY --from=build /opt/hub /opt/hub
ENV PATH="/opt/hub/bin:$PATH" XDG_DATA_HOME=/data
USER hub
WORKDIR /data
ENTRYPOINT ["knowledge-hub"]
CMD ["start"]
