# Multi-stage build for production optimization
FROM python:3.13-slim AS base

# Install UV globally in base image for all stages
# UV is a fast, Rust-based Python package installer (10-100x faster than pip)
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Install system dependencies for building
FROM base AS builder
WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.base.txt ./requirements.base.txt

# Install runtime Python dependencies into a clean prefix using UV
# UV provides significantly faster package installation through parallel downloads
RUN uv pip install --no-cache --compile-bytecode \
    --prefix=/install -r requirements.base.txt

# Development stage for hot reload and debugging
FROM base AS development
WORKDIR /app

# Install development dependencies and tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmagic1 \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Reuse runtime dependencies installed in builder to avoid compiling in dev
COPY --from=builder /install /usr/local

# Copy all application code including docs, tests for development
COPY . .

# Make entrypoint executable
RUN chmod +x docker-entrypoint.sh

# Create necessary directories and user
RUN mkdir -p uploads \
  && groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && chown -R appuser:appgroup /app /app/uploads \
  && find /usr/local/lib/python3.13/site-packages -type d -name "tests" -prune -exec rm -rf '{}' + \
  && find /usr/local/lib/python3.13/site-packages -type d -name "__pycache__" -prune -exec rm -rf '{}' + \
  && find /usr/local/lib/python3.13/site-packages -type f -name "*.pyi" -delete

# Expose port
EXPOSE 8000

# Drop privileges
USER appuser

# Development command with hot reload
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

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

# Copy only the installed packages from builder stage
COPY --from=builder /install /usr/local

# Copy only necessary application code (excluding docs, tests, sample-data)
COPY --chown=appuser:appgroup app/ ./app/
COPY --chown=appuser:appgroup alembic/ ./alembic/
COPY --chown=appuser:appgroup alembic.ini .
COPY --chown=appuser:appgroup docker-entrypoint.sh .

# Make entrypoint executable, create runtime dirs, and prune site-packages bloat
RUN chmod +x docker-entrypoint.sh \
  && mkdir -p /app/uploads \
  && chown -R appuser:appgroup /app/uploads \
  && find /usr/local/lib/python3.13/site-packages -type d -name "tests" -prune -exec rm -rf '{}' + \
  && find /usr/local/lib/python3.13/site-packages -type d -name "__pycache__" -prune -exec rm -rf '{}' + \
  && find /usr/local/lib/python3.13/site-packages -type f -name "*.pyi" -delete

# Expose port
EXPOSE 8000

# Drop privileges
USER appuser

# Command to run the application
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
