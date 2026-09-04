"""Contract tests for the duplicate-timestamp rule (#688).

`docs/contracts/source-interpretation.md`, "Duplicate timestamp amendment
(2026-09-04)": a repeated instant is a parse-time rejection, a repeated relative
time is kept and flagged.
"""

from __future__ import annotations

import hashlib
import io
from uuid import UUID

import pytest

from app.core.csv_processor import CSVProcessor
from app.core.source_interpretation import current_interpretation
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    Run,
)
from app.services.curation_target_identity import measurement_target_identities
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.workers.ingestion import IngestionWorker

API_KEY = "duplicate-timestamp-key"

DUPLICATE_INSTANT_CSV = (
    "Timestamp,OD 600\n"
    "2025-01-15T08:00:00,0.10\n"
    "2025-01-15T09:00:00,0.20\n"
    "2025-01-15T08:00:00,0.30\n"
)
DUPLICATE_RELATIVE_CSV = "Time (h),OD 600\n0,0.10\n0.5,0.20\n0.5,0.20\n"
# 'OD 600' and 'OD600' both resolve to the seeded `od_600` metric.
DUPLICATE_METRIC_CSV = "Timestamp,OD 600,OD600\n2025-01-15T08:00:00,0.10,0.30\n"


def _parse(tmp_path, content: str, name: str = "duplicate.csv") -> dict:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return CSVProcessor(
        db=None,
        require_db=False,
        interpretation=current_interpretation("timeseries", "UTC"),
    ).parse_to_raw(str(path))


def _set_api_key(monkeypatch) -> None:
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(API_KEY.encode()).hexdigest())


def _create_run(name: str) -> str:
    with SessionLocal() as db:
        run = Run(
            workspace_id=LEGACY_QUARANTINE_ID,
            name=name,
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        return str(run.id)


def _ingest(
    client, monkeypatch, filename: str, content: str, *, expect_input_failure: bool = False
) -> dict:
    _set_api_key(monkeypatch)
    with SessionLocal() as db:
        seed_metrics(db)
    run_id = _create_run(f"duplicate timestamps {filename}")
    response = client.post(
        "/api/upload",
        data={"timezone": "UTC", "run_id": run_id},
        files={"file": (filename, io.BytesIO(content.encode("utf-8")), "text/csv")},
        headers={"X-Api-Key": API_KEY},
    )
    assert response.status_code == 202, response.text
    accepted = response.json()
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if expect_input_failure:
            with pytest.raises(CodedIngestionInputError):
                worker.run_once()
        else:
            assert worker.run_once() is not None
    return {**accepted, "run_id": run_id}


def _normalized_rows(data_source_id: str) -> list[tuple[MeasurementNormalized, MeasurementRaw]]:
    with SessionLocal() as db:
        return (
            db.query(MeasurementNormalized, MeasurementRaw)
            .join(MeasurementRaw, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id)
            .filter(MeasurementNormalized.data_source_id == UUID(data_source_id))
            .order_by(MeasurementRaw.row_index)
            .all()
        )


def test_repeated_instant_for_one_column_is_a_coded_parse_rejection(tmp_path):
    result = _parse(tmp_path, DUPLICATE_INSTANT_CSV)

    assert result["success"] is False
    assert result["error_code"] == "duplicate_timestamp"
    assert result["error_context"]["column"] == "OD 600"
    assert result["error_context"]["row_indexes"] == [0, 2]
    assert result["error_context"]["ts_utc"] == "2025-01-15T08:00:00+00:00"
    assert result["raw_records"] == []


def test_one_instant_across_two_metric_columns_is_not_a_duplicate(tmp_path):
    result = _parse(
        tmp_path,
        "Timestamp,OD 600,Temperature (C)\n2025-01-15T08:00:00,0.10,30\n",
        name="two-columns.csv",
    )

    assert result["success"] is True
    assert len(result["raw_records"]) == 2


def test_repeated_relative_time_is_not_a_parse_rejection(tmp_path):
    result = _parse(tmp_path, DUPLICATE_RELATIVE_CSV, name="relative.csv")

    assert result["success"] is True
    assert [record["time_hours"] for record in result["raw_records"]] == [0.0, 0.5, 0.5]


@pytest.mark.integration
def test_duplicate_instant_upload_fails_the_job_and_stages_no_rows(
    requires_postgres, client, monkeypatch
):
    accepted = _ingest(
        client,
        monkeypatch,
        "duplicate-instant.csv",
        DUPLICATE_INSTANT_CSV,
        expect_input_failure=True,
    )

    with SessionLocal() as db:
        job = db.get(IngestionJob, UUID(accepted["job_id"]))
        assert job.status == "dead_letter"
        assert job.error_detail["code"] == "duplicate_timestamp"
        assert job.error_detail["row_indexes"] == [0, 2]
        source_id = UUID(accepted["data_source_id"])
        assert (
            db.query(MeasurementRaw).filter(MeasurementRaw.data_source_id == source_id).count()
            == 0
        )
        assert db.query(Measurement).filter(Measurement.run_id == accepted["run_id"]).count() == 0


@pytest.mark.integration
def test_two_columns_spelling_one_metric_at_one_instant_stage_nothing(
    requires_postgres, client, monkeypatch
):
    accepted = _ingest(
        client,
        monkeypatch,
        "duplicate-metric.csv",
        DUPLICATE_METRIC_CSV,
        expect_input_failure=True,
    )

    with SessionLocal() as db:
        job = db.get(IngestionJob, UUID(accepted["job_id"]))
        assert job.status == "dead_letter"
        assert job.error_detail["code"] == "duplicate_timestamp"
        assert job.error_detail["metric"] == "od_600"
        assert job.error_detail["ts_utc"] == "2025-01-15T08:00:00+00:00"
        assert job.error_detail["columns"] == ["OD 600", "OD600"]
        source_id = UUID(accepted["data_source_id"])
        assert (
            db.query(MeasurementRaw).filter(MeasurementRaw.data_source_id == source_id).count()
            == 0
        )
        assert (
            db.query(MeasurementNormalized)
            .filter(MeasurementNormalized.data_source_id == source_id)
            .count()
            == 0
        )
        assert db.query(Measurement).filter(Measurement.run_id == accepted["run_id"]).count() == 0


@pytest.mark.integration
def test_duplicate_relative_time_persists_both_rows_flagged_and_warned(
    requires_postgres, client, monkeypatch
):
    accepted = _ingest(client, monkeypatch, "duplicate-relative.csv", DUPLICATE_RELATIVE_CSV)

    rows = _normalized_rows(accepted["data_source_id"])
    assert [raw.row_index for _, raw in rows] == [0, 1, 2]
    assert [normalized.quality for normalized, _ in rows] == ["good", "suspect", "suspect"]
    flagged_rules = [
        [flag["rule"] for flag in (normalized.validation_flags or [])] for normalized, _ in rows
    ]
    assert flagged_rules == [[], ["duplicate_timestamp"], ["duplicate_timestamp"]]
    duplicate_flag = rows[1][0].validation_flags[0]
    assert duplicate_flag["severity"] == "warn"
    assert duplicate_flag["params"] == {"time_hours": 0.5, "row_count": 2}

    response = client.get(
        f"/api/runs/{accepted['run_id']}/data?max_points=10000",
        headers={"X-Api-Key": API_KEY},
    )
    assert response.status_code == 200, response.text
    assert response.json()["warnings"] == [
        {
            "code": "duplicate_timestamp",
            "message": "2 curated rows share a time with another row of the same metric",
            "count": 2,
        }
    ]


@pytest.mark.integration
def test_run_data_reports_no_warning_without_duplicates(requires_postgres, client, monkeypatch):
    accepted = _ingest(
        client,
        monkeypatch,
        "distinct-relative.csv",
        "Time (h),OD 600\n0,0.10\n0.5,0.20\n",
    )

    response = client.get(
        f"/api/runs/{accepted['run_id']}/data?max_points=10000",
        headers={"X-Api-Key": API_KEY},
    )
    assert response.status_code == 200, response.text
    assert response.json()["warnings"] == []


@pytest.mark.integration
def test_duplicate_relative_rows_keep_distinct_curation_identities(
    requires_postgres, client, monkeypatch
):
    accepted = _ingest(
        client, monkeypatch, "duplicate-identity.csv", DUPLICATE_RELATIVE_CSV
    )

    with SessionLocal() as db:
        duplicates = (
            db.query(Measurement)
            .filter(Measurement.run_id == accepted["run_id"], Measurement.time_hours == 0.5)
            .order_by(Measurement.id)
            .all()
        )
        assert len(duplicates) == 2
        identities = measurement_target_identities(db, duplicates)

    row_indexes = sorted(identity["primary"]["row_index"] for identity in identities)
    assert row_indexes == [1, 2]
    assert len({identity["primary"]["row_index"] for identity in identities}) == 2
