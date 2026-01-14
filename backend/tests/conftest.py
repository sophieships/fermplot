import os
import sys
from pathlib import Path
import pytest

# Set dummy DATABASE_URL for test collection if not already set
# This allows modules that import database.py to be loaded for unit tests
if not os.getenv("DATABASE_URL"):
    os.environ["DATABASE_URL"] = "postgresql+psycopg://test:test@localhost:5432/test"

# Ensure the backend package root is on sys.path so `import app.*` works
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def requires_postgres():
    db_url = os.getenv("DATABASE_URL", "")
    if not db_url.startswith("postgresql"):
        pytest.skip("Postgres DATABASE_URL required for integration tests")
    return True


@pytest.fixture(scope="session")
def client():
    # Import app lazily to ensure env is set for tests that tweak it
    from app.main import app
    return TestClient(app)
