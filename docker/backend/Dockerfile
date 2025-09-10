# Multi-stage build for production optimization
FROM python:3.11-slim AS base

# Install system dependencies for building
FROM base AS builder
WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir --no-compile -r requirements.txt

# Development stage for hot reload and debugging
FROM base AS development
WORKDIR /app

# Install development dependencies and tools
RUN apt-get update && apt-get install -y \
    git \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy and install Python dependencies (including dev dependencies)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy all application code including docs, tests for development
COPY . .

# Make entrypoint executable
RUN chmod +x docker-entrypoint.sh

# Create necessary directories and user
RUN mkdir -p data uploads \
  && groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && chown -R appuser:appgroup /app /app/data /app/uploads

# Expose port
EXPOSE 8000

# Drop privileges
USER appuser

# Development command with hot reload
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

# Production stage
FROM base AS runner
WORKDIR /app

# Copy only the installed packages from builder stage
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy only necessary application code (excluding docs, tests, sample-data)
COPY app/ ./app/
COPY alembic/ ./alembic/
COPY alembic.ini .
COPY docker-entrypoint.sh .

# Make entrypoint executable
RUN chmod +x docker-entrypoint.sh

# Create necessary directories and user
RUN mkdir -p data uploads \
  && groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && chown -R appuser:appgroup /app /app/data /app/uploads

# Expose port
EXPOSE 8000

# Drop privileges
USER appuser

# Command to run the application
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
