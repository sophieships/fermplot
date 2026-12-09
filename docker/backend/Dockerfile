FROM python:3.13-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UVICORN_LOG_CONFIG=app/core/logging.json

FROM base AS builder
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./

# --frozen installs the lockfile as-is; CI's --locked is what validates it.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

FROM base AS development
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libgraphviz-dev \
    libmagic1 \
    procps \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# uid 999 is what --system assigned; it is pinned so the cache mount below can name its
# owner. A fresh builder otherwise creates that mount root-owned and uv cannot lock it.
RUN groupadd --system --gid 999 appgroup \
  && useradd --system --uid 999 --create-home --no-log-init -g appgroup appuser \
  && install -d -o appuser -g appgroup /app /app/uploads /app/storage /app/storage/uploads /opt/fermplot-venv

COPY --chown=appuser:appgroup pyproject.toml uv.lock ./
ENV UV_PROJECT_ENVIRONMENT=/opt/fermplot-venv
USER appuser
RUN --mount=type=cache,target=/home/appuser/.cache/uv,uid=999,gid=999 \
    uv sync --frozen
ENV PATH="/opt/fermplot-venv/bin:$PATH"

COPY --chown=appuser:appgroup . .
RUN chmod +x docker-entrypoint.sh drop-owner-credentials.sh

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

FROM base AS runner
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && apt-get update && apt-get install -y --no-install-recommends libmagic1 tzdata \
  && rm -rf /var/lib/apt/lists/*

COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

# Root-owned: the entrypoint runs this code and these scripts with the owner's credentials,
# so appuser must not be able to change them.
COPY app/ ./app/
COPY scripts/intake_public_set.jsonl ./scripts/
COPY alembic/ ./alembic/
COPY alembic.ini docker-entrypoint.sh drop-owner-credentials.sh ./

RUN chmod +x docker-entrypoint.sh drop-owner-credentials.sh \
  && mkdir -p /app/uploads \
  && chown -R appuser:appgroup /app/uploads \
  && chmod 0644 /app/.venv/.lock \
  && find / -xdev -perm /6000 -type f -exec chmod a-s {} +

EXPOSE 8000

USER appuser

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
