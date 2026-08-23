# Backend - FermPlot API

FastAPI backend service for processing and serving bioprocess data.

## Tech Stack

- **Framework**: [FastAPI](https://fastapi.tiangolo.com/) 0.135.x
- **Language**: Python 3.13+
- **Database**: SQLAlchemy with PostgreSQL
- **Data Processing**: pandas, numpy, scipy
- **Server**: Uvicorn with standard extras
- **File Handling**: python-multipart, aiofiles
- **Export**: openpyxl for Excel export

## Quick Start

> **PRE-USER DATABASE MODE:** Development databases are disposable. Do not add
> compatibility backfills or preserve local schema states. Update the rolling current
> schema and run `make dev-db-rebuild`. A pull that changes schema requires a rebuild.
> Stop and change this policy before external users or irreplaceable data exist.

### Local Development

This project uses [uv](https://docs.astral.sh/uv/) for Python package management. Install it first:

```bash
# Install uv (macOS/Linux)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Or with Homebrew
brew install uv
```

Then set up your development environment:

```bash
cd backend

# Install all dependencies (uv creates the venv and installs automatically)
uv sync

# Start development server
uv run uvicorn app.main:app --reload --port 8000

# Test the API
curl http://localhost:8000/health
```

### Docker Development

For Docker operations, see the complete guide: [`docker/README.md`](../docker/README.md)

```bash
# Quick start - from project root
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d backend
```

## API Overview

### Base URLs

- **Local development**: `http://localhost:8000` (direct uvicorn)
- **Docker development**: `http://localhost:8100` (mapped from internal port 8000)
- **Health Check**: `GET /health`

For complete API documentation, see [`API.md`](API.md) or visit `/docs` when the server is running.

## Project Structure

```
backend/
├── app/                   # FastAPI application
├── tests/                 # Pytest tests
├── sample-data/           # Test CSV files
├── pyproject.toml         # Dependencies and tool config (PEP 621)
├── uv.lock                # Locked dependency versions
├── alembic.ini            # Database migration config
└── .python-version        # Python version pin (3.13)
```

For detailed structure: `tree backend/app -I '__pycache__'`

## Dependencies Management

Dependencies are managed in `pyproject.toml` using [uv](https://docs.astral.sh/uv/) with dependency groups ([PEP 735](https://peps.python.org/pep-0735/)):

- **`[project.dependencies]`** — Runtime deps (FastAPI, pandas, SQLAlchemy, etc.)
- **`[dependency-groups.test]`** — pytest, pytest-cov, httpx
- **`[dependency-groups.docs]`** — Sphinx, themes, eralchemy
- **`[dependency-groups.dev]`** — Includes test + docs + openpyxl (synced by default)

### Installing Dependencies

```bash
# Local development: everything (dev group is default)
uv sync

# Production deps only
uv sync --no-dev

# CI: production + test only
uv sync --no-dev --group test

# CI: production + docs only
uv sync --no-dev --group docs
```

### Running Commands

Use `uv run` to execute commands in the project environment:

```bash
uv run pytest                        # Run tests
uv run alembic upgrade head          # Run migrations
uv run uvicorn app.main:app --reload # Start dev server
```

### Documentation Build

The Sphinx Makefile resolves the backend uv project automatically, so run it from
the Sphinx directory:

```bash
cd docs/sphinx
make html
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
ALLOWED_ORIGINS=http://localhost:3100,https://fermplot.com

# Server Configuration
HOST=0.0.0.0
PORT=8000

# Rate Limiting
RATE_LIMIT_UPLOAD=5/minute
RATE_LIMIT_DATA=100/minute
RATE_LIMIT_WRITE=30/minute
RATE_LIMIT_AUTH=60/minute
RATE_LIMIT_LOGIN=10/minute
RATE_LIMIT_ACCESS_REQUEST=5/minute
RATE_LIMIT_PASSWORD_RESET=5/minute
RATE_LIMIT_QUERY=20/minute
RATE_LIMIT_VERIFY=2/minute
```

### Rate Limiting

All API rate limits are configured in [`app/core/rate_limit.py`](./app/core/rate_limit.py) and can be overridden with environment variables.

- `RATE_LIMIT_UPLOAD`: file upload endpoints such as `POST /api/upload`
- `RATE_LIMIT_DATA`: standard read endpoints such as list/detail/data fetch routes
- `RATE_LIMIT_WRITE`: mutating endpoints such as create, update, delete, and reprocess
- `RATE_LIMIT_AUTH`: authentication identity endpoints such as `GET /api/auth/me`
- `RATE_LIMIT_LOGIN`: password sign-in (`POST /api/auth/login`), where every request is a guess
- `RATE_LIMIT_ACCESS_REQUEST`: the public sign-up form (`POST /api/auth/request-access`), where every request writes a row and mails an administrator
- `RATE_LIMIT_PASSWORD_RESET`: the public forgot-password form (`POST /api/auth/forgot-password`), where every request may send a mail
- `RATE_LIMIT_QUERY`: heavier compute/query endpoints such as `POST /api/analyze/{file_id}`
- `RATE_LIMIT_VERIFY`: audit hash-chain verification endpoint

Values use SlowAPI's rate string format, for example `5/minute`, `30/minute`, or `100/hour`. If an environment variable is unset, the backend falls back to the defaults shown above.

### Invites and self-service password reset

Both flows hand the person a signed, single-use link rather than a password.
The token carries a fingerprint of the account's current password hash
(`app/core/tokens.py`), so setting the password is what retires the link — no
token store is needed, and a replayed link is refused with `400`.

- **Invite** (`TokenType.INVITE`, `JWT_INVITE_TTL_SECONDS`, default 7 days):
  issued by approving an access request or by `POST /api/users/{id}/invite`;
  accepted at `GET`/`POST /api/auth/accept-invite` via `/invite/accept?token=`.
- **Password reset** (`TokenType.PASSWORD_RESET`, `JWT_PASSWORD_RESET_TTL_SECONDS`,
  default 1 hour): `POST /api/auth/forgot-password` answers `202` for every
  well-formed address — known, unknown, or deactivated — and mails a link only
  when an active account matches, so the form cannot enumerate accounts.
  `GET /api/auth/password-reset?token=` previews the account;
  `POST /api/auth/password-reset` sets the password and starts a session. The
  page is `/reset-password?token=`.

Mail goes through `app/core/mail.py` (`EMAIL_BACKEND=console|ses|disabled`). In
the SES sandbox only verified recipients receive anything, so a reset link for
an outside address is logged and otherwise lost; the person can ask again once
production sending is enabled.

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
cd backend

# Install all dependencies
uv sync

# Development server (auto-reload)
uv run uvicorn app.main:app --reload --port 8000 --log-level debug
```

### 2. Testing

```bash
# Run all tests
uv run pytest

# Run with coverage
uv run pytest --cov=app

# Run specific test file
uv run pytest tests/test_csv_processor.py -v
```

### 3. API Development

```bash
# Start server
uv run uvicorn app.main:app --reload

# Interactive API docs (Swagger UI)
open http://localhost:8000/docs

# Alternative API docs (ReDoc)
open http://localhost:8000/redoc
```

### 4. Database Management

FermPlot currently builds from the single mutable rolling pre-user baseline,
`0001_pre_user_baseline.py` (revision `pre_user_20260823_01`). Schema changes update
that file and bump its revision ID. Local databases at an older ID fail loudly and
must be rebuilt, reseeded, and reingested rather than migrated forward in place.

See [`docs/DATABASE.md`](docs/DATABASE.md#rolling-pre-user-migration-baseline) and
[`../docs/pre-v0-1-migration-policy.md`](../docs/pre-v0-1-migration-policy.md).

```bash
# Initialize or update database from the canonical Alembic path
uv run alembic upgrade head

# Test-lane reset. Requires TEST_DATABASE_URL and
# TEST_MIGRATION_DATABASE_URL; never touches a product database.
make test-db-reset && make test-db-migrate

# Guarded local development rebuild from the repository root. Requires ENV,
# workspace enforcement, DATABASE_URL, and MIGRATION_DATABASE_URL explicitly.
make dev-db-rebuild

# Downgrade is intentionally unsupported. Use the guarded rebuild command.
# Verify with `make ci`; validate end-to-end with `make acceptance`.
```

## API Testing

> These examples use Docker development URLs (port 8100). For local development, use port 8000.

### Using curl

```bash
# Health check
curl http://localhost:8100/health

# Upload a file
curl -X POST "http://localhost:8100/api/upload" \
  -H "X-API-Key: ${DEV_API_KEY}" \
  -H "Content-Type: multipart/form-data" \
  -F "file=@sample-data/synthetic_data_01.csv"

# Get data (replace {file_id} with actual ID)
curl -H "X-API-Key: ${DEV_API_KEY}" \
  "http://localhost:8100/api/data/{file_id}"

# Analyze data
curl -X POST "http://localhost:8100/api/analyze/{file_id}" \
  -H "X-API-Key: ${DEV_API_KEY}" \
  -H "Content-Type: application/json" \
  -d '{"analysis_type": "summary_statistics"}'
```

### Using httpie

```bash
# Upload
http -f POST localhost:8100/api/upload X-API-Key:${DEV_API_KEY} file@sample-data/synthetic_data_01.csv

# Get data
http GET localhost:8100/api/data/{file_id} X-API-Key:${DEV_API_KEY}

# Analysis
http POST localhost:8100/api/analyze/{file_id} X-API-Key:${DEV_API_KEY} analysis_type=summary_statistics
```

## Deployment

### Production Setup

```bash
# Run with Uvicorn in production
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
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

> These examples use Docker development URLs (port 8100). For local development, use port 8000.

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
5. Update and bump the single rolling baseline, then run `make dev-db-rebuild`
6. Follow the commit conventions in the project README
