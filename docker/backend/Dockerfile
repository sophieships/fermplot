FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create necessary directories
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
