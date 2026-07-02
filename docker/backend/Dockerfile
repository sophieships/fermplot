# Multi-stage build for production optimization
FROM python:3.13-slim AS base

# Install UV globally in base image for all stages
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Compile bytecode for faster startup; copy mode for cross-filesystem cache mounts
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Builder stage: install dependencies into .venv
FROM base AS builder
WORKDIR /app

# Install build dependencies (needed for C extensions)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy dependency metadata for caching
COPY pyproject.toml uv.lock ./

# Install production dependencies only (no dev/test/docs groups)
# --frozen uses lockfile as-is without re-resolving (CI uses --locked to validate consistency)
# --no-install-project is unnecessary: without a [build-system] table, uv does not install the project itself
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# Development stage for hot reload and debugging
FROM base AS development
WORKDIR /app

# Install development dependencies and tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libgraphviz-dev \
    libmagic1 \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Copy all application code including docs, tests for development
COPY . .

# Install all dependencies (dev group includes test + docs)
ENV UV_PROJECT_ENVIRONMENT=/opt/fermplot-venv
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen
ENV PATH="/opt/fermplot-venv/bin:$PATH"

# Make entrypoint executable
RUN chmod +x docker-entrypoint.sh

# Create necessary directories and user
RUN mkdir -p uploads /opt/fermplot-venv \
  && groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && chown -R appuser:appgroup /app /app/uploads /opt/fermplot-venv

# Expose port
EXPOSE 8000

# Drop privileges
USER appuser

# Development command with hot reload
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

# Production stage
FROM base AS runner
WORKDIR /app

# Environment to keep image lean
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Create user/group and install runtime dependencies
RUN groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && apt-get update && apt-get install -y --no-install-recommends libmagic1 tzdata \
  && rm -rf /var/lib/apt/lists/*

# Copy only the venv from builder stage
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

# Copy only necessary application code (excluding docs, tests, sample-data)
COPY --chown=appuser:appgroup app/ ./app/
COPY --chown=appuser:appgroup alembic/ ./alembic/
COPY --chown=appuser:appgroup alembic.ini .
COPY --chown=appuser:appgroup docker-entrypoint.sh .

# Make entrypoint executable and create runtime dirs
RUN chmod +x docker-entrypoint.sh \
  && mkdir -p /app/uploads \
  && chown -R appuser:appgroup /app/uploads

# Expose port
EXPOSE 8000

# Drop privileges
USER appuser

# Command to run the application
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
