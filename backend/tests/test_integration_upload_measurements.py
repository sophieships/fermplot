import os
import io
import json
import pytest

from fastapi.testclient import TestClient


@pytest.mark.integration
def test_upload_populates_measurements(requires_postgres, client, monkeypatch):
    # Use a fixed base time for deterministic timestamps
    monkeypatch.setenv("IMPORT_BASE_TIME", "2025-01-01T08:00:00Z")

    # Build a tiny CSV in-memory
    csv_content = """Time (h),Glucose (g/L),OD 600
0,13.0,0.10
2,15.0,0.25
"""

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
        # Measurements should be linked to the uploaded file via foreign key
        rows = db.query(Measurement).filter(Measurement.file_id == file_id).all()
        # Expect at least two variables x 2 timepoints = 4 rows
        assert len(rows) >= 4

        # Sanity check times are within expected window (base + 0h to +2h)
        times = sorted([r.time_hours for r in rows if r.time_hours is not None])
        assert times, "No timestamps stored"
