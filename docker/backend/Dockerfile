# Multi-stage build for optimization
FROM python:3.11-slim as builder

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# Production stage
FROM python:3.11-slim

WORKDIR /app

# Copy Python packages from builder stage
COPY --from=builder /root/.local /root/.local

# Make sure scripts in .local are usable
ENV PATH=/root/.local/bin:$PATH

# Copy application code
COPY . .

# Create necessary directories
RUN mkdir -p data uploads \
  && groupadd --system appgroup \
  && useradd --system --create-home --no-log-init -g appgroup appuser \
  && chown -R appuser:appgroup /app /root/.local /app/data /app/uploads

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request,sys;\n\
        import json;\n\
        try:\n\
            with urllib.request.urlopen('http://localhost:8000/health', timeout=5) as r:\n\
                sys.exit(0 if r.status==200 else 1)\n\
        except Exception:\n\
            sys.exit(1)"

# Expose port
EXPOSE 8000

# Drop privileges
USER appuser

# Command to run the application
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
