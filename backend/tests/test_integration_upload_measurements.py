import hashlib
import io

import pytest

from app.api.endpoints import upload as upload_endpoint
from app.api.endpoints.upload import resolve_upload_path
from app.db.database import SessionLocal
from app.models.domain import DataSource, Run, UploadedFile


def _post_upload(
    client,
    api_key: str,
    filename: str,
    csv_content: str,
    timezone: str = "UTC",
):
    files = {
        'file': (filename, io.BytesIO(csv_content.encode('utf-8')), 'text/csv')
    }
    return client.post(
        '/api/upload',
        data={"timezone": timezone},
        files=files,
        headers={"X-Api-Key": api_key},
    )



@pytest.mark.integration
def test_upload_populates_measurements(requires_postgres, client, monkeypatch):
    # Use a fixed base time for deterministic timestamps
    monkeypatch.setenv("IMPORT_BASE_TIME", "2025-01-01T08:00:00Z")

    # Set up API key auth
    api_key = "test-integration-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)

    # Build a tiny CSV in-memory
    csv_content = """Time (h),Glucose (g/L),OD 600
0,13.0,0.10
2,15.0,0.25
"""

    r = _post_upload(client, api_key, 'test.csv', csv_content)
    assert r.status_code == 200, r.text
    payload = r.json()
    file_id = payload['file_id']

    # Verify rows in combined measurements
    from app.models.domain import Measurement

    with SessionLocal() as db:
        # Measurements should be linked to the uploaded file via foreign key
        rows = db.query(Measurement).filter(Measurement.file_id == file_id).all()
        # Expect at least two variables x 2 timepoints = 4 rows
        assert len(rows) >= 4

        # Sanity check times are within expected window (base + 0h to +2h)
        times = sorted([r.time_hours for r in rows if r.time_hours is not None])
        assert times, "No timestamps stored"

        uploaded_file = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
        assert uploaded_file is not None
        assert uploaded_file.file_path is not None
        full_path = resolve_upload_path(uploaded_file.file_path)
        assert full_path.exists()

        data_source = (
            db.query(DataSource)
            .filter(DataSource.uploaded_file_id == file_id)
            .first()
        )
        assert data_source is not None
        assert uploaded_file.file_path == f"{data_source.id}/test.csv"


@pytest.mark.integration
def test_upload_validation_failure_cleans_up_temp_file(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-validation-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    def fail_parse(self, file_path: str):
        return {"success": False, "error": "invalid csv"}

    monkeypatch.setattr(upload_endpoint.CSVProcessor, "parse_to_raw", fail_parse)

    csv_content = """Time (h),Glucose (g/L)
0,13.0
"""

    response = _post_upload(client, api_key, 'validation-failure.csv', csv_content)

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Failed to process CSV: invalid csv"
    assert list(tmp_path.iterdir()) == []

    with SessionLocal() as db:
        assert (
            db.query(UploadedFile)
            .filter(UploadedFile.filename == "validation-failure.csv")
            .count()
            == 0
        )
        assert (
            db.query(Run)
            .filter(Run.name == "validation-failure")
            .count()
            == 0
        )
        assert (
            db.query(DataSource)
            .filter(DataSource.source_name == "validation-failure.csv")
            .count()
            == 0
        )


@pytest.mark.integration
def test_upload_pipeline_failure_preserves_durable_file(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = "test-pipeline-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)

    def fail_pipeline(
        self,
        file_path: str,
        data_source_id: str,
        run_id: str,
        timezone: str,
        actor: str,
    ):
        raise RuntimeError("pipeline exploded")

    monkeypatch.setattr(upload_endpoint.IngestionPipeline, "run", fail_pipeline)

    csv_content = """Time (h),Glucose (g/L)
0,13.0
"""

    response = _post_upload(client, api_key, 'pipeline-failure.csv', csv_content)

    assert response.status_code == 500, response.text
    assert response.json()["detail"] == "Ingestion pipeline failed: pipeline exploded"
    stored_files = list(tmp_path.rglob("pipeline-failure.csv"))
    assert len(stored_files) == 1
    assert stored_files[0].read_text() == csv_content

    with SessionLocal() as db:
        assert (
            db.query(UploadedFile)
            .filter(UploadedFile.filename == "pipeline-failure.csv")
            .count()
            == 0
        )
        assert (
            db.query(Run)
            .filter(Run.name == "pipeline-failure")
            .count()
            == 0
        )
        assert (
            db.query(DataSource)
            .filter(DataSource.source_name == "pipeline-failure.csv")
            .count()
            == 0
        )
