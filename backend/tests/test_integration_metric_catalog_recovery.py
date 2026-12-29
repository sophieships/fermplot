"""End-to-end cover for the empty-metric-catalog fault and its recovery."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text

from app.db import reprocess_uploads
from app.db.database import SessionLocal
from app.db.reprocess_uploads import (
    ReprocessUploadsError,
    reprocess_workspace_uploads,
)
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    AuditLog,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    Run,
    Unit,
    UploadedFile,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import INGEST_WORKSPACE_SLUG, ingest_session, keyed

QA_SAMPLES = Path(__file__).resolve().parents[1] / "sample-data" / "v2" / "qa"


def _upload(auth, client, filename: str) -> dict:
    content = (QA_SAMPLES / filename).read_bytes()
    response = client.post(
        "/api/upload",
        data={"timezone": "UTC"},
        files={"file": (filename, io.BytesIO(content), "text/csv")},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 202, response.text
    accepted = response.json()
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        assert worker.run_once() is not None
    detail_response = client.get(
        f"/api/ingestions/{accepted['job_id']}",
        headers={"Authorization": auth},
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


@pytest.mark.core
@pytest.mark.integration
def test_empty_catalog_fails_ingestion_and_reprocess_recovers_compare(
    requires_postgres,
    client,
    monkeypatch,
):
    auth = ingest_session()
    _empty_the_metric_catalog()

    payloads = [
        _upload(auth, client, "run_1001_clean.csv"),
        _upload(auth, client, "run_1002_do_probe_spike.csv"),
    ]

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
            assert job.error_message and job.error_message.endswith(
                "The metric catalog is empty; seed it with 'python -m app.db.seeds.runner metrics'"
            )

            uploaded_file = db.get_one(UploadedFile, UUID(payload["file_id"]))
            assert uploaded_file.status == "failed"
            assert uploaded_file.upload_metadata is not None
            assert uploaded_file.upload_metadata["ingestion_error"] == job.error_message

            run = db.get_one(Run, UUID(payload["run_id"]))
            assert run.status == "draft"
            assert run.data_revision == 0
            assert run.run_start_ts_utc is None
            assert (
                db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run.id).count()
                == 0
            )

    comparison = client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": run_ids,
            "alignment": "relative",
        },
        headers={"Authorization": auth},
    )
    assert comparison.status_code == 200, comparison.text
    empty_body = comparison.json()
    assert empty_body["series"] == []
    assert empty_body["metrics"] == []
    assert [warning["code"] for warning in empty_body["warnings"]] == [
        "no_curated_measurements",
        "no_curated_measurements",
    ]
    assert {warning["detail"]["run_id"] for warning in empty_body["warnings"]} == set(run_ids)
    assert all(
        warning["detail"]["unresolved_mapping_count"] > 0 for warning in empty_body["warnings"]
    )

    with SessionLocal() as db:
        with pytest.raises(ReprocessUploadsError):
            reprocess_workspace_uploads(db, workspace_slug=INGEST_WORKSPACE_SLUG)

    with SessionLocal() as db:
        seed_metrics(db)
        temperature = db.query(MeasurementType).filter(MeasurementType.code == "temperature").one()
        temperature.default_unit_id = db.query(Unit).filter(Unit.symbol == "C").one().id
        db.commit()

    with SessionLocal() as db:
        preview = reprocess_workspace_uploads(
            db,
            workspace_slug=INGEST_WORKSPACE_SLUG,
            dry_run=True,
        )
    assert preview.empty_data_sources == 2
    assert {outcome.outcome for outcome in preview.outcomes} == {"would-reprocess"}

    with SessionLocal() as db:
        result = reprocess_workspace_uploads(db, workspace_slug=INGEST_WORKSPACE_SLUG)
    assert result.failures == ()
    assert result.empty_data_sources == 2
    assert all(outcome.rows_curated > 0 for outcome in result.outcomes)

    with SessionLocal() as db:
        repeat = reprocess_workspace_uploads(db, workspace_slug=INGEST_WORKSPACE_SLUG)
    assert repeat.empty_data_sources == 0
    assert repeat.outcomes == ()

    with SessionLocal() as db:
        for payload in payloads:
            data_source_id = UUID(payload["data_source_id"])
            assert (
                db.query(MeasurementChannel)
                .filter(MeasurementChannel.data_source_id == data_source_id)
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

            uploaded_file = db.get_one(UploadedFile, UUID(payload["file_id"]))
            assert uploaded_file.status == "completed"
            assert "ingestion_error" not in (uploaded_file.upload_metadata or {})

            run = db.get_one(Run, UUID(payload["run_id"]))
            assert run.status == "completed"
            assert run.data_revision == 1
            moves = [
                (row.before_json["status"], row.after_json["status"])
                for row in db.query(AuditLog).filter(
                    AuditLog.target_type == "run",
                    AuditLog.target_id == str(run.id),
                    AuditLog.action == "update",
                )
            ]
            assert moves == [("draft", "completed")]
            assert run.run_start_ts_utc is None
            assert run.run_end_ts_utc is None
            source = db.get_one(DataSource, data_source_id)
            assert source.origin_provenance == "relative_frame"
            assert (
                db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run.id).count() > 0
            )

    comparison = client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": run_ids,
            "alignment": "relative",
        },
        headers={"Authorization": auth},
    )
    assert comparison.status_code == 200, comparison.text
    body = comparison.json()
    assert body["alignment"]["mode"] == "relative"
    assert body["metrics"]
    assert body["series"]
    assert [warning["code"] for warning in body["warnings"]] != ["no_curated_measurements"]
    assert {series["run_id"] for series in body["series"]} == set(run_ids)
    assert sum(len(series["times"]) for series in body["series"]) > 0


@pytest.mark.integration
def test_seeded_catalog_keeps_uploads_completed(requires_postgres, client, monkeypatch):
    auth = ingest_session()
    with SessionLocal() as db:
        seed_metrics(db)
        temperature = db.query(MeasurementType).filter(MeasurementType.code == "temperature").one()
        temperature.default_unit_id = db.query(Unit).filter(Unit.symbol == "C").one().id
        db.commit()

    payload = _upload(auth, client, "run_1001_clean.csv")

    assert payload["status"] == "completed"
    assert not any("metric catalog" in warning for warning in payload["warnings"])
    header = (QA_SAMPLES / "run_1001_clean.csv").read_text().splitlines()[0].split(",")
    assert payload["columns_detected"] == [column.strip() for column in header]
    assert payload["time_ranges"] and set(payload["time_ranges"]) <= set(header)
    with SessionLocal() as db:
        run = db.get_one(Run, UUID(payload["run_id"]))
        assert run.status == "completed"
        assert run.data_revision == 1
        assert db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run.id).count() > 0
        source = db.get(DataSource, UUID(payload["data_source_id"]))
        assert source is not None


@pytest.mark.integration
def test_the_sweep_command_exits_non_zero_when_a_source_fails(
    requires_postgres, client, monkeypatch, capsys
):
    auth = ingest_session()
    _empty_the_metric_catalog()
    payload = _upload(auth, client, "run_1001_clean.csv")
    assert payload["status"] == "dead_letter"
    with SessionLocal() as db:
        seed_metrics(db)
        db.commit()

    def unreadable(self, **_):
        raise RuntimeError("stored source unreadable")

    monkeypatch.setattr(IngestionPipeline, "reprocess", unreadable)
    monkeypatch.setattr(sys, "argv", ["reprocess_uploads", "--workspace", INGEST_WORKSPACE_SLUG])

    assert reprocess_uploads.main() == 1
    assert "[failed] run_1001_clean.csv" in capsys.readouterr().out
