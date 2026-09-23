# The dedicated report export image: the Python coordinator, Node with the bundled pure
# renderer, a pinned Chromium and bundled fonts. Build context is the repository root.
# Chromium lives here and nowhere else; the API and backend images never get a browser.

# Pinned by digest (Bun 1.3.14), the same base as docker/frontend/Dockerfile.
FROM oven/bun:1@sha256:e10577f0db68676a7024391c6e5cb4b879ebd17188ab750cf10024a6d700e5c4 AS bundler
WORKDIR /src
COPY frontend/package.json frontend/bun.lock ./
# PUPPETEER_SKIP_DOWNLOAD: the postinstall pulls ~630 MB of Chromium the bundle never uses.
RUN PUPPETEER_SKIP_DOWNLOAD=1 bun install --frozen-lockfile
COPY frontend/tsconfig.json ./
COPY frontend/src ./src
RUN mkdir -p /out \
  && bun build src/export/render-entry.ts --target=node --outfile=/out/render.js \
  && bun -e 'console.log(require("echarts/package.json").version)' > /out/echarts-version \
  && bun -e 'console.log(require("crypto").createHash("sha256").update(require("fs").readFileSync(require.resolve("echarts/dist/echarts.js"))).digest("hex"))' > /out/echarts-sha256 \
  && bun -e 'import { PUBLICATION_PROFILE, PUBLICATION_CHART_THEME } from "./src/export/publication-html"; console.log(JSON.stringify({profile: PUBLICATION_PROFILE, theme: PUBLICATION_CHART_THEME}))' > /out/profile.json

FROM python:3.13-slim-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

FROM base AS builder
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends build-essential \
  && rm -rf /var/lib/apt/lists/*
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

FROM builder AS dev-builder
RUN apt-get update && apt-get install -y --no-install-recommends libgraphviz-dev pkg-config \
  && rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen

FROM base AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EXPORT_RENDER_ROOT=/opt/fermplot-export \
    EXPORT_TEMP_DIR=/tmp/fermplot-export
RUN groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && rm /etc/apt/sources.list.d/debian.sources \
  && printf '%s\n' \
    'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/20260906T000000Z bookworm main' \
    'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian-security/20260906T000000Z bookworm-security main' \
    > /etc/apt/sources.list \
  && apt-get update && apt-get install -y --no-install-recommends \
    chromium fonts-dejavu-core libmagic1 procps tzdata \
  && rm -rf /var/lib/apt/lists/* \
  && mkdir -p /tmp/fermplot-export && chown appuser:appgroup /tmp/fermplot-export
COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=bundler /out/ /opt/fermplot-export/
COPY docker/export/build-manifest.py /opt/fermplot-export/build-manifest.py
RUN python /opt/fermplot-export/build-manifest.py /opt/fermplot-export/build.json \
  && cat /opt/fermplot-export/build.json
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH"

FROM runtime AS development
COPY --from=dev-builder /app/.venv /app/.venv
COPY --chown=appuser:appgroup backend/pyproject.toml backend/alembic.ini ./
COPY --chown=appuser:appgroup backend/alembic/ ./alembic/
COPY --chown=appuser:appgroup backend/app/ ./app/
USER appuser
CMD ["python", "-m", "app.workers.export_runtime"]

FROM runtime AS runner
COPY --from=builder /app/.venv /app/.venv
COPY --chown=appuser:appgroup backend/app/ ./app/
USER appuser
CMD ["python", "-m", "app.workers.export_runtime"]
