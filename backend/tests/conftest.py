import os
import pytest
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

