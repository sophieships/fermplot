# Backend - FermPlot API

FastAPI backend service for processing and serving bioprocess data.

## Tech Stack

- **Framework**: [FastAPI](https://fastapi.tiangolo.com/) 0.116.x
- **Language**: Python 3.13+
- **Database**: SQLAlchemy with PostgreSQL
- **Data Processing**: pandas, numpy, scipy
- **Server**: Uvicorn with standard extras
- **File Handling**: python-multipart, aiofiles
- **Export**: openpyxl for Excel export

## Quick Start

### Local Development (with UV - Recommended)

UV provides significantly faster package installation (10-100x faster than pip). Install it first:

```bash
# Install UV (macOS/Linux)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Or with Homebrew
brew install uv
```

Then set up your development environment:

```bash
cd backend

# Create virtual environment and install dependencies
uv venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install all dev dependencies
uv pip install -r requirements.all.txt

# Start development server
uvicorn app.main:app --reload --port 8000

# Test the API
curl http://localhost:8100/health
```

### Local Development (with pip - Alternative)

If you prefer using pip:

```bash
# Check for existing virtual environment or create new one
if [ ! -d "venv" ]; then
  python -m venv venv
fi
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Start development server
uvicorn app.main:app --reload --port 8000

# Test the API
curl http://localhost:8100/health
```

### Docker Development

For Docker operations, see the complete guide: [`docker/README.md`](../docker/README.md)

```bash
# Quick start - from project root
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d backend
```

## API Overview

### Base URLs

- **Development**: `http://localhost:8100`
- **Docker**: `http://localhost:8100` (mapped from internal port 8000)
- **Health Check**: `GET /health`

For complete API documentation, see [`API.md`](API.md) or visit `/docs` when the server is running.

## Project Structure

```
backend/
├── app/                   # FastAPI application
├── sample-data/           # Test CSV files
├── tests/                 # Pytest tests
├── requirements.txt       # Main requirements (includes base)
├── requirements.base.txt  # Runtime dependencies only
├── requirements.test.txt  # Testing dependencies (pytest, coverage)
├── requirements.docs.txt  # Documentation dependencies (Sphinx)
├── requirements.dev.txt   # Development tools
└── requirements.all.txt   # All dependencies (convenience)
```

For detailed structure: `tree backend/app -I '__pycache__'`

## Dependencies Management

The project uses a modular approach to Python dependencies for optimized Docker images and faster CI/CD. **UV is the recommended package manager** for faster installation.

### Requirements Files Structure

- **`requirements.base.txt`** - Runtime dependencies only (FastAPI, pandas, SQLAlchemy, etc.)
  - Used in production Docker images for minimal size
  - Includes alembic for database migrations in the entrypoint

- **`requirements.test.txt`** - Testing dependencies (pytest, pytest-cov, httpx)
  - Includes base requirements via `-r requirements.base.txt`
  - Used in CI workflows for test execution

- **`requirements.docs.txt`** - Documentation dependencies (Sphinx, themes)
  - Includes base requirements for API introspection
  - Used in documentation build workflows

- **`requirements.dev.txt`** - Development tools (currently minimal)
  - For IDE support and development-only packages
  - Includes base requirements

- **`requirements.all.txt`** - Convenience aggregator for local development
  - Includes all requirement files for complete local setup

- **`requirements.txt`** - Main file that includes base requirements
  - Maintained for compatibility with standard tooling

### Installing with UV (Recommended)

```bash
# Production: minimal runtime dependencies
uv pip install -r requirements.base.txt

# Testing: base + test tools
uv pip install -r requirements.test.txt

# Documentation: base + Sphinx
uv pip install -r requirements.docs.txt

# Local development: everything
uv pip install -r requirements.all.txt
```

### Installing with pip (Alternative)

```bash
# Production: minimal runtime dependencies
pip install -r requirements.base.txt

# Testing: base + test tools
pip install -r requirements.test.txt

# Documentation: base + Sphinx
pip install -r requirements.docs.txt

# Local development: everything
pip install -r requirements.all.txt

# Standard (base only)
pip install -r requirements.txt
```

## Environment Configuration

### Environment Variables

```bash
# Database
DATABASE_URL=postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@db:5432/fermplot  # PostgreSQL
# For development: postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@localhost:5532/fermplot

# File Storage
UPLOAD_STORAGE_DIR=./storage/uploads  # Durable source files under backend/storage/uploads

# CORS (comma-separated origins)
ALLOWED_ORIGINS=http://localhost:3100,http://localhost:3101

# Server Configuration
HOST=0.0.0.0
PORT=8000

# Rate Limiting
RATE_LIMIT_UPLOAD=5/minute
RATE_LIMIT_DATA=100/minute
RATE_LIMIT_WRITE=30/minute
RATE_LIMIT_AUTH=60/minute
RATE_LIMIT_QUERY=20/minute
RATE_LIMIT_VERIFY=2/minute
```

### Rate Limiting

All API rate limits are configured in [`app/core/rate_limit.py`](./app/core/rate_limit.py) and can be overridden with environment variables.

- `RATE_LIMIT_UPLOAD`: file upload endpoints such as `POST /api/upload`
- `RATE_LIMIT_DATA`: standard read endpoints such as list/detail/data fetch routes
- `RATE_LIMIT_WRITE`: mutating endpoints such as create, update, delete, and reprocess
- `RATE_LIMIT_AUTH`: authentication identity endpoints such as `GET /api/auth/me`
- `RATE_LIMIT_QUERY`: heavier compute/query endpoints such as `POST /api/analyze/{file_id}`
- `RATE_LIMIT_VERIFY`: audit hash-chain verification endpoint

Values use SlowAPI's rate string format, for example `5/minute`, `30/minute`, or `100/hour`. If an environment variable is unset, the backend falls back to the defaults shown above.

### pgAdmin Access (Development)

For local database inspection with pgAdmin, the Postgres container is published on host port `5532` in development. Connect using:

- Host: `localhost`
- Port: `5532`
- Username: `fermplot`
- Password: `fermplot`
- Database: `fermplot`

Details and verification steps are in `docker/README.md` under "Database Access (pgAdmin)".

### Docker Environment

When running in Docker, the following directories are mounted:

- `/app/uploads` - File uploads
- `/app/data` - Application data files
- `/app/sample-data` - Sample CSV files (read-only)

## Data Processing


### Processing Pipeline

1. **CSV Upload** - File validation and initial parsing
2. **Data Extraction** - Time series identification and unit parsing
3. **Database Storage** - Structured storage with proper indexing
4. **API Serving** - JSON responses with filtering and pagination


## Development Workflow

### 1. Local Setup

```bash
# Virtual environment (if not already activated)
if [ ! -d "venv" ]; then
  python -m venv venv
fi
source venv/bin/activate

# Dependencies
pip install -r requirements.txt

# Development server (auto-reload)
uvicorn app.main:app --reload --port 8000 --log-level debug
```

### 2. Testing

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=app

# Run specific test file
pytest tests/test_csv_processor.py -v
```

### 3. API Development

```bash
# Start server
uvicorn app.main:app --reload

# Interactive API docs (Swagger UI)
open http://localhost:8100/docs

# Alternative API docs (ReDoc)
open http://localhost:8100/redoc
```

### 4. Database Management

```bash
# Initialize database (if needed)
python -c "from app.db.database import engine, Base; Base.metadata.create_all(engine)"

# Run database migrations
python -m alembic upgrade head

# Reset database (Warning: deletes all data)
python -m alembic downgrade base && python -m alembic upgrade head
```

## API Testing

### Using curl

```bash
# Health check
curl http://localhost:8100/health

# Upload a file
curl -X POST "http://localhost:8100/api/upload" \
  -H "Content-Type: multipart/form-data" \
  -F "file=@sample-data/synthetic_data_01.csv"

# Get data (replace {file_id} with actual ID)
curl "http://localhost:8100/api/data/{file_id}"

# Analyze data
curl -X POST "http://localhost:8100/api/analyze/{file_id}" \
  -H "Content-Type: application/json" \
  -d '{"analysis_type": "summary_statistics"}'
```

### Using httpie

```bash
# Upload
http -f POST localhost:8100/api/upload file@sample-data/synthetic_data_01.csv

# Get data
http GET localhost:8100/api/data/{file_id}

# Analysis
http POST localhost:8100/api/analyze/{file_id} analysis_type=summary_statistics
```

## Deployment

### Production Setup

```bash
# Install with production server
pip install gunicorn

# Run with Gunicorn
gunicorn app.main:app -w 4 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000

# Or with Uvicorn in production
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
```

### Docker Production

```bash
# Build production image
docker build -t fermplot-backend .

# Run production container
docker run -d \
  -p 8100:8000 \
  -v ./uploads:/app/uploads \
  -v ./data:/app/data \
  -e DATABASE_URL=postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@postgres:5432/fermplot \
  --name fermplot-backend \
  fermplot-backend
```

## Monitoring

### Health Checks

```bash
# Readiness check (includes a database probe)
curl http://localhost:8100/health

# Check API response time
time curl -s http://localhost:8100/health
```

### Logging

The application uses Python's built-in logging:

```python
import logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
```

### Performance

- **Database indexes** on time columns for fast filtering
- **Pandas optimization** for large CSV processing
- **Async file handling** with aiofiles
- **Connection pooling** via SQLAlchemy

## Troubleshooting

### Common Issues

1. **Import errors**
   ```bash
   # Ensure you're in the backend directory
   cd backend
   python -m app.main
   ```

2. **Database locked**
   ```bash
   # Database connection issues - restart the server
   pkill -f uvicorn
   uvicorn app.main:app --reload
   ```

3. **Permission errors**
   ```bash
   # Check upload directory permissions
   ls -la uploads/
   chmod 755 uploads/
   ```

4. **Memory issues with large files**
   ```bash
   # Increase available memory or process in chunks
   ulimit -v 4194304  # 4GB virtual memory limit
   ```

### Development Tips

- Use FastAPI's automatic interactive docs at `/docs`
- Enable debug logging: `--log-level debug`
- Test with sample data files for consistent results
- Use pytest fixtures for database testing
- Monitor database size in development: `du -sh data/`

## Contributing

1. Follow Python PEP 8 style guidelines
2. Write tests for new endpoints and functions
3. Update API documentation for changes
4. Test with multiple CSV file formats
5. Ensure database migrations are backward compatible
6. Follow the commit conventions in the project README
