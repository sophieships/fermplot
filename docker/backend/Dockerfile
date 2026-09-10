FROM python:3.13-slim AS base

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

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

COPY . .

ENV UV_PROJECT_ENVIRONMENT=/opt/fermplot-venv
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen
ENV PATH="/opt/fermplot-venv/bin:$PATH"

RUN chmod +x docker-entrypoint.sh

RUN mkdir -p uploads storage/uploads /opt/fermplot-venv \
  && groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && chown -R appuser:appgroup /app /app/uploads /opt/fermplot-venv

EXPOSE 8000

USER appuser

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

COPY --chown=appuser:appgroup app/ ./app/
COPY --chown=appuser:appgroup alembic/ ./alembic/
COPY --chown=appuser:appgroup alembic.ini .
COPY --chown=appuser:appgroup docker-entrypoint.sh .

RUN chmod +x docker-entrypoint.sh \
  && mkdir -p /app/uploads \
  && chown -R appuser:appgroup /app/uploads

EXPOSE 8000

USER appuser

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
