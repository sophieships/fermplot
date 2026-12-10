"""Contract tests for the duplicate-timestamp rule (#688).

`docs/contracts/source-interpretation.md`, "Duplicate timestamp amendment
(2026-09-04)": a repeated instant is a parse-time rejection, a repeated relative
time is kept and flagged.
"""

from __future__ import annotations

import io
from contextlib import contextmanager
from uuid import UUID

import pytest
from sqlalchemy import event

from app.core.csv_processor import CSVProcessor
from app.core.record_producers import ParseResult
from app.core.source_interpretation import current_interpretation
from app.db.database import SessionLocal, engine
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    Run,
)
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.services.initiating_authority import host_operator
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    keyed,
    prepare_catalog,
)
from tests.unit_resolution_support import (
    ingest_auth as ingest_auth,
)

DUPLICATE_INSTANT_CSV = (
    "Timestamp,OD 600\n"
    "2025-01-15T08:00:00,0.10\n"
    "2025-01-15T09:00:00,0.20\n"
    "2025-01-15T08:00:00,0.30\n"
)
DUPLICATE_RELATIVE_CSV = "Time (h),OD 600\n0,0.10\n0.5,0.20\n0.5,0.20\n"
# 'OD 600' and 'OD600' both resolve to the seeded `od_600` metric.
DUPLICATE_METRIC_CSV = "Timestamp,OD 600,OD600\n2025-01-15T08:00:00,0.10,0.30\n"


def _parse(tmp_path, content: str, name: str = "duplicate.csv") -> ParseResult:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return CSVProcessor(
        interpretation=current_interpretation("timeseries", "UTC"),
    ).parse_to_raw(str(path))


def _create_run(name: str) -> str:
    with SessionLocal() as db:
        run = Run(
            workspace_id=INGEST_WORKSPACE_ID,
            name=name,
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        return str(run.id)


def _ingest(
    auth, client, filename: str, content: str, *, expect_input_failure: bool = False
) -> dict:
    with SessionLocal() as db:
        seed_metrics(db)
    run_id = _create_run(f"duplicate timestamps {filename}")
    response = client.post(
        "/api/upload",
        data={"timezone": "UTC", "run_id": run_id},
        files={"file": (filename, io.BytesIO(content.encode("utf-8")), "text/csv")},
        headers=keyed({"Authorization": auth}),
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


@contextmanager
def _counted_statements() -> list[str]:
    """Record every SQL statement the shared engine runs inside the block."""
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _run_data(auth, client, run_id: str):
    return client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v2&max_points=10000",
        headers={"Authorization": auth},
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
    ingest_auth, requires_postgres, client, monkeypatch
):
    accepted = _ingest(
        ingest_auth,
        client,
        "duplicate-instant.csv",
        DUPLICATE_INSTANT_CSV,
        expect_input_failure=True,
    )

    with SessionLocal() as db:
        job = db.get_one(IngestionJob, UUID(accepted["job_id"]))
        assert job.status == "dead_letter"
        assert job.error_detail["code"] == "duplicate_timestamp"
        assert job.error_detail["row_indexes"] == [0, 2]
        source_id = UUID(accepted["data_source_id"])
        assert (
            db.query(MeasurementRaw).filter(MeasurementRaw.data_source_id == source_id).count() == 0
        )
        assert db.query(Measurement).filter(Measurement.run_id == accepted["run_id"]).count() == 0


@pytest.mark.integration
def test_independent_columns_record_one_metric_at_the_same_instant(
    ingest_auth, requires_postgres, client, monkeypatch
):
    accepted = _ingest(
        ingest_auth,
        client,
        "duplicate-metric.csv",
        DUPLICATE_METRIC_CSV,
    )

    with SessionLocal() as db:
        job = db.get_one(IngestionJob, UUID(accepted["job_id"]))
        assert job.status == "completed"
        rows = db.query(Measurement).filter(Measurement.run_id == accepted["run_id"]).all()
        assert sorted(row.value_numeric for row in rows) == [0.1, 0.3]
        assert len({row.acquisition_id for row in rows}) == 2
        assert all(row.acquisition_id is not None and row.quality == "good" for row in rows)
        assert {row.observation_origin["column_name"] for row in rows} == {"OD 600", "OD600"}


@pytest.mark.integration
def test_duplicate_relative_time_persists_both_rows_flagged_and_warned(
    ingest_auth, requires_postgres, client, monkeypatch
):
    accepted = _ingest(ingest_auth, client, "duplicate-relative.csv", DUPLICATE_RELATIVE_CSV)

    rows = _normalized_rows(accepted["data_source_id"])
    assert [raw.row_index for _, raw in rows] == [0, 1, 2]
    assert [normalized.quality for normalized, _ in rows] == ["good", "suspect", "suspect"]
    flagged_rules = [
        [flag["rule"] for flag in (normalized.validation_flags or [])] for normalized, _ in rows
    ]
    assert flagged_rules == [[], ["duplicate_timestamp"], ["duplicate_timestamp"]]
    duplicate_flag = rows[1][0].validation_flags[0]
    assert duplicate_flag["severity"] == "warn"
    assert duplicate_flag["params"] == {"row_count": 2}

    response = client.get(
        f"/api/runs/{accepted['run_id']}/data?series_representation=acquisition-v2&max_points=10000",
        headers={"Authorization": ingest_auth},
    )
    assert response.status_code == 200, response.text
    assert response.json()["warnings"] == [
        {
            "code": "duplicate_timestamp",
            "message": "2 curated rows share a time with another row of the same metric",
            "count": 2,
            "detail": [
                {
                    "metric": "od_600",
                    "time_hours": 0.5,
                    "row_indexes": [1, 2],
                    "acquisition_id": str(rows[0][0].acquisition_id),
                    "columns": ["OD 600"],
                }
            ],
        }
    ]


@pytest.mark.integration
def test_disagreeing_relative_pair_reads_in_source_order_after_each_reprocess(
    ingest_auth, requires_postgres, client, monkeypatch
):
    prepare_catalog()
    accepted = _ingest(
        ingest_auth,
        client,
        "disagreeing-relative.csv",
        "Time (h),Glucose (g/L)\n0,2.0\n0.5,3.0\n0.5,1.0\n",
    )

    for _ in range(2):
        with SessionLocal() as db:
            enqueue_reprocess_job(
                db,
                host_operator("tester", INGEST_WORKSPACE_ID),
                data_source_id=accepted["data_source_id"],
                actor="duplicate-order-test",
            )
            db.commit()
        with SessionLocal() as db:
            job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
            assert job.status == "completed"

        response = _run_data(ingest_auth, client, accepted["run_id"])
        assert response.status_code == 200, response.text
        [variable] = response.json()["variables"]
        assert variable["times"] == [0.0, 0.5, 0.5]
        assert variable["values"] == [2.0, 3.0, 1.0]


@pytest.mark.integration
def test_interleaved_probes_keep_separate_origins_without_time_collisions(
    ingest_auth, requires_postgres, client, monkeypatch
):
    accepted = _ingest(
        ingest_auth,
        client,
        "interleaved.csv",
        "Time (h),OD 600,OD600\n0,1,\n1,,100\n2,3,\n3,,200\n",
    )
    with SessionLocal() as db:
        rows = db.query(Measurement).filter(Measurement.run_id == accepted["run_id"]).all()
        by_acquisition = {}
        for row in rows:
            by_acquisition.setdefault(row.acquisition_id, []).append(row.value_numeric)
        assert sorted(sorted(values) for values in by_acquisition.values()) == [[1, 3], [100, 200]]
        assert sorted(sum(values) / len(values) for values in by_acquisition.values()) == [2, 150]
        assert all(row.acquisition_id is not None for row in rows)


@pytest.mark.integration
def test_run_data_reports_no_warning_without_duplicates(
    ingest_auth, requires_postgres, client, monkeypatch
):
    accepted = _ingest(
        ingest_auth,
        client,
        "distinct-relative.csv",
        "Time (h),OD 600\n0,0.10\n0.5,0.20\n",
    )

    response = client.get(
        f"/api/runs/{accepted['run_id']}/data?series_representation=acquisition-v2&max_points=10000",
        headers={"Authorization": ingest_auth},
    )
    assert response.status_code == 200, response.text
    assert response.json()["warnings"] == []


@pytest.mark.integration
def test_duplicate_relative_rows_keep_distinct_curation_identities(
    ingest_auth, requires_postgres, client, monkeypatch
):
    accepted = _ingest(ingest_auth, client, "duplicate-identity.csv", DUPLICATE_RELATIVE_CSV)

    listing = client.get(
        "/api/data/normalized",
        params={"run_id": accepted["run_id"]},
        headers={"Authorization": ingest_auth},
    )
    assert listing.status_code == 200, listing.text
    duplicates = [row for row in listing.json()["measurements"] if row["time_hours"] == 0.5]
    assert sorted(row["row_index"] for row in duplicates) == [1, 2]

    marked = client.post(
        "/api/curation/measurements/mark-invalid",
        json={
            "points": [
                {key: duplicates[0][key] for key in ("data_source_id", "column_name", "row_index")}
            ],
            "reason": "Second reading is the repeat",
        },
        headers=keyed({"Authorization": ingest_auth}),
    )
    assert marked.status_code == 200, marked.text
    listing = client.get(
        "/api/data/normalized",
        params={"run_id": accepted["run_id"]},
        headers={"Authorization": ingest_auth},
    )
    assert {
        row["row_index"]: row["curated_quality"]
        for row in listing.json()["measurements"]
        if row["time_hours"] == 0.5
    } == {
        duplicates[0]["row_index"]: "bad",
        duplicates[1]["row_index"]: duplicates[1]["curated_quality"],
    }


@pytest.mark.integration
def test_rows_without_ingestion_lineage_raise_no_warning(
    ingest_auth, requires_postgres, client, monkeypatch
):
    """Two pre-lineage files share a NULL job id; that is not a duplicate (#688 review)."""
    with SessionLocal() as db:
        seed_metrics(db)
    run_id = _create_run("legacy rows without lineage")
    with SessionLocal() as db:
        metric_id = db.query(MeasurementType.id).filter(MeasurementType.code == "od_600").scalar()
        db.add_all(
            Measurement(
                workspace_id=INGEST_WORKSPACE_ID,
                run_id=UUID(run_id),
                measurement_type_id=metric_id,
                time_hours=0.0,
                value_numeric=value,
                quality="good",
                measurement_metadata={
                    "variable_name": "od_600",
                    "variable_display_name": "OD 600",
                    "unit_symbol": "AU",
                },
            )
            for value in (0.10, 0.30)
        )
        db.commit()

    response = _run_data(ingest_auth, client, run_id)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["variables"] == []
    assert payload["eligibility_exclusions"] == []
    assert payload["warnings"] == []


@pytest.mark.integration
def test_run_data_statement_count_does_not_grow_with_measurements(
    ingest_auth, requires_postgres, client, monkeypatch
):
    small = _ingest(ingest_auth, client, "small-relative.csv", DUPLICATE_RELATIVE_CSV)
    # Offset past the fixture's own times so the extra rows add volume, not duplicates.
    large_rows = "".join(f"{10 + index / 10},{index / 100}\n" for index in range(1, 60))
    large = _ingest(
        ingest_auth,
        client,
        "large-relative.csv",
        DUPLICATE_RELATIVE_CSV + large_rows,
    )

    with _counted_statements() as small_statements:
        small_response = _run_data(ingest_auth, client, small["run_id"])
    with _counted_statements() as large_statements:
        large_response = _run_data(ingest_auth, client, large["run_id"])

    assert small_response.status_code == 200, small_response.text
    assert large_response.status_code == 200, large_response.text
    warnings = [response.json()["warnings"] for response in (large_response, small_response)]
    for response_warnings in warnings:
        for warning in response_warnings:
            for detail in warning["detail"]:
                detail.pop("acquisition_id")
    assert warnings[0] == warnings[1]
    # The warning is read from the ingestion job's recorded summary, so the response
    # runs the same statements whether the run holds 3 curated rows or 62.
    assert len(large_statements) == len(small_statements)


def test_projected_relative_duplicates_keep_the_source_policy():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from uuid import uuid4

    from app.services.ingestion_pipeline import IngestionPipeline

    metric = MeasurementType(id=uuid4(), code="od_600", name="OD 600")
    job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
    projected_acquisition, export_acquisition = uuid4(), uuid4()
    rows = [
        MeasurementNormalized(
            id=uuid4(),
            acquisition_id=acquisition_id,
            raw_measurement_id=uuid4(),
            job_id=job.id,
            data_source_id=job.data_source_id,
            measurement_type_id=metric.id,
            time_hours=0.5,
            ts_utc=datetime(2025, 1, 1, tzinfo=UTC),
            time_source=time_source,
            value_numeric=0.2,
            quality="good",
        )
        for acquisition_id, time_source in [
            (projected_acquisition, "projected"),
            (projected_acquisition, "projected"),
            (export_acquisition, "export"),
            (export_acquisition, "export"),
        ]
    ]
    db = MagicMock()
    query = db.query.return_value.filter.return_value
    query.all.side_effect = [rows, [metric]]
    query.with_entities.return_value.all.return_value = [
        SimpleNamespace(id=row.raw_measurement_id, row_index=index, column_name="OD 600")
        for index, row in enumerate(rows)
    ]

    IngestionPipeline(db)._step_validate(job)

    assert [row.quality for row in rows] == ["suspect", "suspect", "good", "good"]
    assert [[flag["rule"] for flag in row.validation_flags or []] for row in rows] == [
        ["duplicate_timestamp"],
        ["duplicate_timestamp"],
        [],
        [],
    ]
    assert job.step_details["validate"]["duplicate_time"] == {
        "row_count": 2,
        "groups": [
            {
                "metric": "od_600",
                "acquisition_id": str(projected_acquisition),
                "time_hours": 0.5,
                "columns": ["OD 600"],
                "row_indexes": [0, 1],
            }
        ],
    }
