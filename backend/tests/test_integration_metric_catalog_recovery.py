"""End-to-end cover for the empty-metric-catalog fault and its recovery.

Reproduces what beta hit: a database with no ``measurement_types`` rows, an
upload that parses fine and normalizes nothing, and a compare call with no
series to return. Then seeds the catalog, sweeps the workspace with
``app.db.reprocess_uploads``, and asserts the data comes back.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.db.reprocess_uploads import (
    ReprocessUploadsError,
    reprocess_workspace_uploads,
)
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    Run,
    UploadedFile,
)
from app.workers.ingestion import IngestionWorker

QA_SAMPLES = Path(__file__).resolve().parents[1] / "sample-data" / "v2" / "qa"
QUARANTINE_SLUG = "legacy-quarantine"
API_KEY = "test-metric-catalog-recovery-key"


def _set_api_key(monkeypatch) -> None:
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(API_KEY.encode()).hexdigest())


def _upload(client, filename: str) -> dict:
    content = (QA_SAMPLES / filename).read_bytes()
    response = client.post(
        "/api/upload",
        data={"timezone": "UTC"},
        files={"file": (filename, io.BytesIO(content), "text/csv")},
        headers={"X-Api-Key": API_KEY},
    )
    assert response.status_code == 202, response.text
    accepted = response.json()
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        assert worker.run_once() is not None
    detail_response = client.get(
        f"/api/ingestions/{accepted['job_id']}",
        headers={"X-Api-Key": API_KEY},
    )
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    result = detail["result"] or {}
    return {**accepted, **result, "status": detail["status"], "job": detail}


def _empty_the_metric_catalog() -> None:
    with SessionLocal() as db:
        db.execute(text("DELETE FROM metric_mappings"))
        db.execute(text("DELETE FROM measurement_types"))
        db.commit()


@pytest.mark.integration
def test_empty_catalog_fails_ingestion_and_reprocess_recovers_compare(
    requires_postgres,
    client,
    monkeypatch,
):
    """The whole fault and the whole recovery, in the order an operator runs it."""
    _set_api_key(monkeypatch)
    _empty_the_metric_catalog()

    payloads = [
        _upload(client, "run_1001_clean.csv"),
        _upload(client, "run_1002_do_probe_spike.csv"),
    ]

    # 1. The job endpoint says the worker produced nothing, and says why safely.
    for payload in payloads:
        assert payload["job"]["step_details"]["parse"]["total_rows"] > 0
        assert payload["status"] == "dead_letter"
        assert payload["job"]["error_code"] == "no_columns_matched_metric_catalog"
        assert payload["job"]["safe_error_message"] == (
            "No uploaded columns matched the metric catalog."
        )

    run_ids = [payload["run_id"] for payload in payloads]
    with SessionLocal() as db:
        for payload in payloads:
            job = (
                db.query(IngestionJob)
                .filter(IngestionJob.data_source_id == UUID(payload["data_source_id"]))
                .order_by(IngestionJob.created_at.desc())
                .first()
            )
            assert job is not None
            assert job.status == "dead_letter"
            assert job.failure_kind == "permanent"
            assert job.error_detail["code"] == "no_columns_matched_metric_catalog"
            assert job.error_detail["rows_normalized"] == 0
            assert job.error_detail["metric_catalog_size"] == 0

            uploaded_file = db.get(UploadedFile, UUID(payload["file_id"]))
            assert uploaded_file.status == "failed"

            run = db.get(Run, UUID(payload["run_id"]))
            # A run with nothing curated is not a completed run.
            assert run.status == "draft"
            assert run.data_revision == 0
            assert run.run_start_ts_utc is None
            assert db.query(Measurement).filter(Measurement.run_id == run.id).count() == 0

    # 2. Compare has nothing to plot, which is the symptom users reported.
    comparison = client.post(
        "/api/runs/compare",
        json={"run_ids": run_ids, "alignment": "relative"},
        headers={"X-Api-Key": API_KEY},
    )
    assert comparison.status_code == 200, comparison.text
    empty_body = comparison.json()
    assert empty_body["series"] == []
    assert empty_body["metrics"] == []
    # The empty payload has to explain itself, or the page cannot tell an
    # un-ingested run from one the filters emptied.
    assert [warning["code"] for warning in empty_body["warnings"]] == [
        "no_curated_measurements",
        "no_curated_measurements",
    ]
    assert {warning["detail"]["run_id"] for warning in empty_body["warnings"]} == set(run_ids)
    assert all(
        warning["detail"]["unresolved_mapping_count"] > 0 for warning in empty_body["warnings"]
    )

    # 3. The sweep refuses to run while the catalog is still empty.
    with SessionLocal() as db:
        with pytest.raises(ReprocessUploadsError):
            reprocess_workspace_uploads(db, workspace_slug=QUARANTINE_SLUG)

    # 4. Seed the catalog, then sweep.
    with SessionLocal() as db:
        seed_metrics(db)

    with SessionLocal() as db:
        preview = reprocess_workspace_uploads(
            db,
            workspace_slug=QUARANTINE_SLUG,
            dry_run=True,
        )
    assert preview.empty_data_sources == 2
    assert {outcome.outcome for outcome in preview.outcomes} == {"would-reprocess"}

    with SessionLocal() as db:
        result = reprocess_workspace_uploads(db, workspace_slug=QUARANTINE_SLUG)
    assert result.failures == ()
    assert result.empty_data_sources == 2
    assert all(outcome.rows_curated > 0 for outcome in result.outcomes)

    # 5. Idempotent: a second sweep finds nothing left to do.
    with SessionLocal() as db:
        repeat = reprocess_workspace_uploads(db, workspace_slug=QUARANTINE_SLUG)
    assert repeat.empty_data_sources == 0
    assert repeat.outcomes == ()

    # 6. The data, the run boundaries, and the job status all recovered.
    with SessionLocal() as db:
        for payload in payloads:
            data_source_id = UUID(payload["data_source_id"])
            assert (
                db.query(MeasurementNormalized)
                .filter(MeasurementNormalized.data_source_id == data_source_id)
                .count()
                > 0
            )
            job = (
                db.query(IngestionJob)
                .filter(IngestionJob.data_source_id == data_source_id)
                .order_by(IngestionJob.created_at.desc())
                .first()
            )
            assert job.status == "completed"
            assert job.error_message is None

            uploaded_file = db.get(UploadedFile, UUID(payload["file_id"]))
            assert uploaded_file.status == "completed"
            assert "ingestion_error" not in (uploaded_file.upload_metadata or {})

            run = db.get(Run, UUID(payload["run_id"]))
            assert run.status == "completed"
            assert run.data_revision == 1
            assert run.run_start_ts_utc is not None
            assert run.run_end_ts_utc is not None
            assert db.query(Measurement).filter(Measurement.run_id == run.id).count() > 0

    # 7. Compare now returns plottable series for both runs.
    comparison = client.post(
        "/api/runs/compare",
        json={"run_ids": run_ids, "alignment": "relative"},
        headers={"X-Api-Key": API_KEY},
    )
    assert comparison.status_code == 200, comparison.text
    body = comparison.json()
    assert body["alignment"]["mode"] == "relative"
    assert body["metrics"]
    assert body["series"]
    assert [warning["code"] for warning in body["warnings"]] != ["no_curated_measurements"]
    assert {series["run_id"] for series in body["series"]} == set(run_ids)
    assert sum(series["point_count"] for series in body["series"]) > 0


@pytest.mark.integration
def test_seeded_catalog_keeps_uploads_completed(requires_postgres, client, monkeypatch):
    """The new failure path must not fire on a healthy ingestion."""
    _set_api_key(monkeypatch)
    with SessionLocal() as db:
        seed_metrics(db)

    payload = _upload(client, "run_1001_clean.csv")

    assert payload["status"] == "completed"
    assert not any("metric catalog" in warning for warning in payload["warnings"])
    with SessionLocal() as db:
        run = db.get(Run, UUID(payload["run_id"]))
        assert run.status == "completed"
        assert run.data_revision == 1
        assert db.query(Measurement).filter(Measurement.run_id == run.id).count() > 0
        source = db.get(DataSource, UUID(payload["data_source_id"]))
        assert source is not None
