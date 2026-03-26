import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

# Set dummy DATABASE_URL for test collection if not already set
# This allows modules that import database.py to be loaded for unit tests
if not os.getenv("DATABASE_URL"):
    os.environ["DATABASE_URL"] = "postgresql+psycopg://test:test@localhost:5532/test"

# Use a temporary upload directory for tests to avoid permission issues.
if not os.getenv("UPLOAD_STORAGE_DIR"):
    os.environ["UPLOAD_STORAGE_DIR"] = tempfile.mkdtemp(prefix="fermplot-uploads-")

# Ensure the backend package root is on sys.path so `import app.*` works
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(scope="session")
def requires_postgres():
    db_url = os.getenv("DATABASE_URL", "")
    if not db_url.startswith("postgresql"):
        pytest.skip("Postgres DATABASE_URL required for integration tests")
    try:
        engine = create_engine(db_url)
        with engine.connect():
            pass
    except OperationalError as exc:
        pytest.skip(f"Postgres not available: {exc}")
    return True


@pytest.fixture(scope="session")
def client():
    # Import app lazily to ensure env is set for tests that tweak it
    try:
        import magic  # noqa: F401
    except Exception as exc:
        pytest.skip(f"libmagic not available: {exc}")
    from app.core.rate_limit import limiter
    from app.main import app

    # Disable rate limiting in tests — rate limit behavior has dedicated
    # tests in test_rate_limit_configuration.py that re-enable it locally.
    limiter.enabled = False
    return TestClient(app)
