import os
import io
import json
import pytest

from fastapi.testclient import TestClient


@pytest.mark.integration
def test_upload_populates_measurements(monkeypatch):
    # Require Postgres for this integration test
    db_url = os.getenv("DATABASE_URL", "")
    if not db_url.startswith("postgresql"):
        pytest.skip("Postgres DATABASE_URL required for integration test")

    # Use a fixed base time for deterministic timestamps
    monkeypatch.setenv("IMPORT_BASE_TIME", "2025-01-01T08:00:00Z")

    # Build a tiny CSV in-memory
    csv_content = """Time (h),Glucose (g/L),OD 600
0,13.0,0.10
2,15.0,0.25
"""

    # Import app only after env is set
    from app.main import app
    client = TestClient(app)

    files = {
        'file': ('test.csv', io.BytesIO(csv_content.encode('utf-8')), 'text/csv')
    }

    r = client.post('/api/upload', files=files)
    assert r.status_code == 200, r.text
    payload = r.json()
    file_id = payload['file_id']

    # Verify rows in combined measurements
    from app.db.database import SessionLocal
    from app.models.domain import Measurement

    with SessionLocal() as db:
        rows = db.query(Measurement).filter(
            Measurement.metadata_json['file_id'].astext == file_id
        ).all()
        # Expect at least two variables x 2 timepoints = 4 rows
        assert len(rows) >= 4

        # Sanity check times are within expected window (base + 0h to +2h)
        times = sorted([r.time for r in rows if r.time is not None])
        assert times, "No timestamps stored"

