"""Contract tests for the duplicate-timestamp rule (#688).

A repeated instant is a parse-time rejection, while a repeated relative time is
kept and flagged.
"""

from __future__ import annotations

import io
from contextlib import contextmanager
from uuid import UUID

import pytest
from sqlalchemy import event, select

from app.core.csv_processor import CSVProcessor
from app.core.record_producers import ParseResult
from app.core.source_interpretation import current_interpretation
from app.db.database import SessionLocal, engine
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    Run,
    ValueCondition,
)
from app.services.ingestion_pipeline import CodedIngestionInputError, NormalizedPoint
from app.services.initiating_authority import host_operator
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.ingestion_job_fixtures import stored_source as stored_source
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    keyed,
    mapping_for,
    prepare_catalog,
    reprocess_ingestion,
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


def _channels(data_source_id: str) -> list[MeasurementChannel]:
    with SessionLocal() as db:
        channels = (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.data_source_id == UUID(data_source_id))
            .order_by(MeasurementChannel.column_name)
            .all()
        )
        for ch in channels:
            db.expunge(ch)
        return channels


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
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.data_source_id == source_id)
            .count()
            == 0
        )
        assert (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.run_id == UUID(accepted["run_id"]))
            .count()
            == 0
        )


def _confirm_od_probes(client, auth, accepted):
    for column in ("OD 600", "OD600"):
        mapping = mapping_for(accepted["run_id"], column)
        assert mapping.measurement_type_id is None and mapping.candidates_json == ["od_600"]
        response = client.patch(
            f"/api/metric-mappings/{mapping.id}",
            json={"measurement_type_code": "od_600", "confirm": True},
            headers=keyed({"Authorization": auth}),
        )
        assert response.status_code == 200, response.text
    reprocess_ingestion(client, auth, accepted["data_source_id"])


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
        assert db.get_one(IngestionJob, UUID(accepted["job_id"])).status == "completed"
    _confirm_od_probes(client, ingest_auth, accepted)
    with SessionLocal() as db:
        channels = (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.run_id == UUID(accepted["run_id"]))
            .all()
        )
        assert sorted(v for ch in channels for v in ch.value) == [0.1, 0.3]
        assert len({ch.acquisition_id for ch in channels}) == 2
        assert all(
            ch.acquisition_id is not None
            and (ch.quality is None or all(CHANNEL_QUALITY_CODES[q] == "good" for q in ch.quality))
            for ch in channels
        )
        assert {ch.column_name for ch in channels} == {"OD 600", "OD600"}


@pytest.mark.integration
def test_duplicate_relative_time_persists_both_rows_flagged_and_warned(
    ingest_auth, requires_postgres, client, monkeypatch
):
    accepted = _ingest(ingest_auth, client, "duplicate-relative.csv", DUPLICATE_RELATIVE_CSV)

    [channel] = _channels(accepted["data_source_id"])
    assert list(channel.row_index) == [0, 1, 2]
    assert [
        CHANNEL_QUALITY_CODES[q] if channel.quality is not None else "good"
        for q in (channel.quality or [0] * channel.point_count)
    ] == ["good", "suspect", "suspect"]
    flag_detail = channel.flag_detail or {}
    flagged_rules = [
        [flag["rule"] for flag in flag_detail.get(str(row_idx), [])]
        for row_idx in channel.row_index
    ]
    assert flagged_rules == [[], ["duplicate_timestamp"], ["duplicate_timestamp"]]
    duplicate_flag = flag_detail["1"][0]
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
                    "acquisition_id": str(channel.acquisition_id),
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
    _confirm_od_probes(client, ingest_auth, accepted)
    with SessionLocal() as db:
        channels = (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.run_id == UUID(accepted["run_id"]))
            .all()
        )
        by_acquisition: dict[UUID, list[float]] = {}
        for ch in channels:
            by_acquisition.setdefault(ch.acquisition_id, []).extend(ch.value)
        assert sorted(sorted(values) for values in by_acquisition.values()) == [[1, 3], [100, 200]]
        assert sorted(sum(values) / len(values) for values in by_acquisition.values()) == [2, 150]
        assert all(ch.acquisition_id is not None for ch in channels)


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
            "change_reason": "data_curation",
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


@pytest.mark.integration
def test_projected_relative_duplicates_keep_the_source_policy(stored_source):
    from datetime import UTC, datetime
    from uuid import uuid4

    from app.services.ingestion_pipeline import IngestionPipeline

    db, _source, job = stored_source
    metric = db.scalars(select(MeasurementType).where(MeasurementType.code == "od_600")).one()
    projected_acquisition, export_acquisition = uuid4(), uuid4()
    segment_id = uuid4()
    rows = [
        NormalizedPoint(
            job_id=job.id,
            data_source_id=job.data_source_id,
            acquisition_id=acquisition_id,
            acquisition_source_segment_id=segment_id,
            row_index=index,
            column_name="OD 600",
            measurement_type_id=metric.id,
            measurement_type_version=1,
            metric_mapping_id=None,
            time_hours=0.5,
            ts_utc=datetime(2025, 1, 1, tzinfo=UTC),
            time_source=time_source,
            timezone=None,
            unit_id=None,
            unit_resolution="absent",
            original_unit_id=None,
            value_numeric=0.2,
            original_value=0.2,
            value_condition=ValueCondition.FINITE,
            quality="good",
        )
        for index, (acquisition_id, time_source) in enumerate(
            [
                (projected_acquisition, "projected"),
                (projected_acquisition, "projected"),
                (export_acquisition, "export"),
                (export_acquisition, "export"),
            ]
        )
    ]
    IngestionPipeline(db)._step_validate(job, rows)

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
