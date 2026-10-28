"""Run-origin integration contracts across ingestion, reads, updates, and reprocess."""

from __future__ import annotations

import hashlib
import io
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError

from app.db.database import SessionLocal
from app.models.domain import (
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    ProcessPhase,
    Run,
    Sample,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, keyed, register_ingest_principal

API_KEY = "run-origin-integration"
T0 = datetime(2025, 1, 1, 8, tzinfo=UTC)


def _authorize(monkeypatch) -> None:
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(API_KEY.encode()).hexdigest())
    register_ingest_principal(API_KEY)


def _create_run(name: str) -> UUID:
    with SessionLocal() as db:
        run = Run(
            workspace_id=INGEST_WORKSPACE_ID,
            name=name,
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        return run.id


def _upload(client, *, run_id: UUID, filename: str, content: str) -> dict:
    response = client.post(
        "/api/upload",
        data={"run_id": str(run_id), "timezone": "UTC"},
        files={"file": (filename, io.BytesIO(content.encode()), "text/csv")},
        headers=keyed({"X-Api-Key": API_KEY}),
    )
    assert response.status_code == 202, response.text
    return response.json()


def _run_next_job() -> IngestionJob:
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert isinstance(job, IngestionJob)
        assert job.status == "completed"
        return job


def _timestamp_csv(start_hour: int) -> str:
    return (
        "Timestamp,OD 600\n"
        f"2025-01-0{1 + start_hour // 24}T08:00:00Z,0.10\n"
        f"2025-01-0{1 + start_hour // 24}T09:00:00Z,0.25\n"
    )


@pytest.mark.integration
@pytest.mark.parametrize("upload_order", [(24, 0), (0, 24)], ids=["late-first", "early-first"])
def test_timestamp_sources_share_origin_in_both_upload_orders(
    requires_postgres,
    client,
    monkeypatch,
    upload_order,
):
    _authorize(monkeypatch)
    run_id = _create_run(f"origin order {upload_order}")
    jobs = []

    for start_hour in upload_order:
        payload = _upload(
            client,
            run_id=run_id,
            filename=f"start-{start_hour}.csv",
            content=_timestamp_csv(start_hour),
        )
        jobs.append(_run_next_job())
        with SessionLocal() as db:
            assert db.get(Run, run_id).data_revision == len(jobs)
            assert db.get(IngestionJob, UUID(payload["job_id"])).status == "completed"

    with SessionLocal() as db:
        run = db.get(Run, run_id)
        assert run.origin_ts_utc == T0
        assert run.origin_kind == "derived"
        rows = (
            db.query(Measurement)
            .filter(Measurement.run_id == run_id)
            .order_by(Measurement.ts_utc)
            .all()
        )
        assert [row.time_hours for row in rows] == [0.0, 1.0, 24.0, 25.0]
        assert run.data_revision == 2

    parses = [job.step_details["parse"] for job in jobs]
    assert [parse["origin_rebased"] for parse in parses] == [True, upload_order[1] == 0]
    # Rows are rewritten only when the origin moved backwards over rows that were
    # already in another frame; the first origin costs nothing.
    assert [parse["origin_rows_rebased"] > 0 for parse in parses] == [
        False,
        upload_order[1] == 0,
    ]


@pytest.mark.integration
def test_relative_source_stays_unanchored_with_coded_provenance(
    requires_postgres,
    client,
    monkeypatch,
):
    _authorize(monkeypatch)
    run_id = _create_run("historical relative frame")
    payload = _upload(
        client,
        run_id=run_id,
        filename="historical-relative.csv",
        content="Time (h),OD 600\n6.5,0.10\n9.0,0.25\n",
    )
    _run_next_job()

    with SessionLocal() as db:
        run = db.get(Run, run_id)
        source = db.get(DataSource, UUID(payload["data_source_id"]))
        rows = (
            db.query(Measurement)
            .filter(Measurement.run_id == run_id)
            .order_by(Measurement.time_hours)
            .all()
        )
        assert (run.origin_ts_utc, run.origin_kind) == (None, None)
        assert (run.run_start_ts_utc, run.run_end_ts_utc) == (None, None)
        assert source.origin_provenance == "relative_frame"
        assert [row.time_hours for row in rows] == [6.5, 9.0]
        assert all(row.ts_utc is None for row in rows)


@pytest.mark.integration
def test_run_data_origin_matches_measurement_elapsed_hours(
    requires_postgres,
    client,
    monkeypatch,
):
    _authorize(monkeypatch)
    run_id = _create_run("run data origin")
    _upload(
        client,
        run_id=run_id,
        filename="run-data-origin.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    response = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v1&max_points=10000",
        headers={"X-Api-Key": API_KEY},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    origin = datetime.fromisoformat(body["origin_ts_utc"])
    with SessionLocal() as db:
        rows = db.query(Measurement).filter(Measurement.run_id == run_id).all()
        assert body["origin_kind"] == "derived"
        assert all(row.time_hours == (row.ts_utc - origin).total_seconds() / 3600 for row in rows)
        assert body["unified_time"] == []
        assert body["eligibility_exclusions"][0]["ineligibility_reason"] == "reported_unit_missing"
        assert body["eligibility_exclusions"][0]["count"] == len(rows)


@pytest.mark.integration
def test_declared_origin_rebases_once_and_resists_derived_candidates(
    requires_postgres,
    client,
    monkeypatch,
):
    _authorize(monkeypatch)
    run_id = _create_run("declared origin")
    _upload(
        client,
        run_id=run_id,
        filename="declared-late.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    declared = datetime(2025, 1, 1, 0, tzinfo=UTC)
    response = client.patch(
        f"/api/runs/{run_id}",
        json={"origin_ts_utc": declared.isoformat()},
        headers={"X-Api-Key": API_KEY, "Idempotency-Key": f"declare-{run_id}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"] == {
        "kind": "run",
        "id": str(run_id),
        "data_revision": "2",
    }
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        assert run.data_revision == 2
        assert [
            row.time_hours
            for row in db.query(Measurement)
            .filter(Measurement.run_id == run_id)
            .order_by(Measurement.ts_utc)
        ] == [32.0, 33.0]

    _upload(
        client,
        run_id=run_id,
        filename="declared-earlier.csv",
        content="Timestamp,OD 600\n2024-12-31T23:00:00Z,0.5\n",
    )
    _run_next_job()
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        assert (run.origin_ts_utc, run.origin_kind) == (declared, "declared")
        assert run.data_revision == 3


@pytest.mark.integration
def test_reprocess_reproduces_identical_time_hours(
    requires_postgres,
    client,
    monkeypatch,
):
    _authorize(monkeypatch)
    run_id = _create_run("reprocess origin")
    payload = _upload(
        client,
        run_id=run_id,
        filename="reprocess-origin.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    source_id = UUID(payload["data_source_id"])
    with SessionLocal() as db:
        before = _layer_times(db, source_id, run_id)
        enqueue_reprocess_job(
            db,
            data_source_id=str(source_id),
            actor="run-origin-test",
        )
        db.commit()

    _run_next_job()
    with SessionLocal() as db:
        assert _layer_times(db, source_id, run_id) == before
        assert db.get(Run, run_id).origin_ts_utc == T0.replace(day=2)


def _layer_times(db, source_id: UUID, run_id: UUID) -> dict[str, list[float]]:
    return {
        "raw": sorted(
            row.time_hours
            for row in db.query(MeasurementRaw).filter(MeasurementRaw.data_source_id == source_id)
        ),
        "normalized": sorted(
            row.time_hours
            for row in db.query(MeasurementNormalized).filter(
                MeasurementNormalized.data_source_id == source_id
            )
        ),
        "curated": sorted(
            row.time_hours for row in db.query(Measurement).filter(Measurement.run_id == run_id)
        ),
    }


@pytest.mark.integration
def test_phase_and_sample_hours_follow_an_earlier_origin(
    requires_postgres,
    client,
    monkeypatch,
):
    """Rows the frontend reads by elapsed hours must move with the origin (#633 rework 4)."""
    _authorize(monkeypatch)
    run_id = _create_run("phase rebase")
    _upload(
        client,
        run_id=run_id,
        filename="phase-late.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    january_2 = datetime(2025, 1, 2, 8, tzinfo=UTC)
    with SessionLocal() as db:
        assert db.get(Run, run_id).origin_ts_utc == january_2
        db.add(
            ProcessPhase(
                run_id=run_id,
                phase_type="production",
                start_ts_utc=january_2 + timedelta(hours=24),
                end_ts_utc=january_2 + timedelta(hours=30),
                start_time_hours=24.0,
                end_time_hours=30.0,
            )
        )
        # One bound absolute, one relative: chk_process_phases_time_order compares
        # the relative pair, so both have to leave in the same frame.
        db.add(
            ProcessPhase(
                run_id=run_id,
                phase_type="batch",
                start_ts_utc=january_2,
                end_ts_utc=None,
                start_time_hours=0.0,
                end_time_hours=6.0,
            )
        )
        db.add(
            Sample(
                run_id=run_id,
                sample_code="S1",
                sample_ts_utc=january_2 + timedelta(hours=24),
                sample_time_hours=24.0,
            )
        )
        db.commit()

    _upload(
        client,
        run_id=run_id,
        filename="phase-early.csv",
        content=_timestamp_csv(0),
    )
    _run_next_job()

    with SessionLocal() as db:
        assert db.get(Run, run_id).origin_ts_utc == T0
        phases = {
            phase.phase_type: phase
            for phase in db.query(ProcessPhase).filter(ProcessPhase.run_id == run_id)
        }
        sample = db.query(Sample).filter(Sample.run_id == run_id).one()
        production = phases["production"]
        assert (production.start_time_hours, production.end_time_hours) == (48.0, 54.0)
        mixed = phases["batch"]
        assert (mixed.start_time_hours, mixed.end_time_hours) == (24.0, 30.0)
        assert sample.sample_time_hours == 48.0


@pytest.mark.integration
def test_a_failed_generation_leaves_the_run_time_frame_untouched(
    requires_postgres,
    client,
    monkeypatch,
):
    """Parsing reads the origin; only a published generation may move it (#633 rework 1)."""
    _authorize(monkeypatch)
    run_id = _create_run("failed generation origin")
    _upload(
        client,
        run_id=run_id,
        filename="published-late.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    with SessionLocal() as db:
        before = _run_time_frame(db, run_id)

    _upload(
        client,
        run_id=run_id,
        filename="unmapped-early.csv",
        content="Timestamp,Qqzz Widget Index\n2025-01-01T08:00:00Z,0.10\n",
    )
    with SessionLocal() as db:
        failed = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert failed is not None
        assert failed.status == "dead_letter"

    with SessionLocal() as db:
        assert _run_time_frame(db, run_id) == before


def _run_time_frame(db, run_id: UUID) -> tuple:
    run = db.get(Run, run_id)
    return (
        run.origin_ts_utc,
        run.origin_kind,
        run.run_start_ts_utc,
        run.run_end_ts_utc,
        run.data_revision,
        sorted(
            row.time_hours for row in db.query(Measurement).filter(Measurement.run_id == run_id)
        ),
    )


@pytest.mark.integration
def test_a_curated_row_without_lineage_is_left_alone(requires_postgres, client, monkeypatch):
    """`normalized_measurement_id` is ON DELETE SET NULL, so NULL is a cut lineage, not a frame."""
    _authorize(monkeypatch)
    run_id = _create_run("orphaned curated row")
    _upload(
        client,
        run_id=run_id,
        filename="orphan-origin.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    orphan_ts = datetime(2025, 6, 1, 12, tzinfo=UTC)
    with SessionLocal() as db:
        metric_id = db.query(Measurement.measurement_type_id).limit(1).scalar()
        orphan = Measurement(
            workspace_id=INGEST_WORKSPACE_ID,
            run_id=run_id,
            measurement_type_id=metric_id,
            time_hours=99.0,
            ts_utc=orphan_ts,
            value_numeric=1.0,
        )
        db.add(orphan)
        db.commit()
        orphan_id = orphan.id

    response = client.patch(
        f"/api/runs/{run_id}",
        json={"origin_ts_utc": datetime(2025, 1, 1, 0, tzinfo=UTC).isoformat()},
        headers={"X-Api-Key": API_KEY, "Idempotency-Key": f"orphan-{run_id}"},
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        orphan = db.get(Measurement, orphan_id)
        assert (orphan.ts_utc, orphan.time_hours) == (orphan_ts, 99.0)


@pytest.mark.integration
@pytest.mark.parametrize("origin_kind", ["derived", "declared"])
def test_first_origin_projects_existing_timestamp_only_sample(
    requires_postgres, client, monkeypatch, tmp_path, origin_kind
):
    from app.api.endpoints import upload as upload_endpoint

    _authorize(monkeypatch)
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    run_id = _create_run("timestamp sample before origin")
    headers = {"X-Api-Key": API_KEY}
    response = client.post(
        f"/api/runs/{run_id}/samples", headers=keyed(headers),
        json={"sample_code": "timestamp-first", "sample_ts_utc": (T0 + timedelta(hours=2)).isoformat()},
    )
    assert response.status_code == 201, response.text
    sample_id = response.json()["result"]["id"]
    assert client.get(f"/api/samples/{sample_id}", headers=headers).json()["sample_time_hours"] is None
    revision = int(response.json()["result"]["data_revision"])
    if origin_kind == "derived":
        _upload(client, run_id=run_id, filename="first-origin.csv", content=_timestamp_csv(0))
        _run_next_job()
    else:
        declared = client.patch(
            f"/api/runs/{run_id}",
            headers={**headers, "Idempotency-Key": f"sample-origin-{run_id}"},
            json={"origin_ts_utc": T0.isoformat()},
        )
        assert declared.status_code == 200, declared.text
    with SessionLocal() as db:
        sample = db.query(Sample).filter(Sample.run_id == run_id).one()
        assert sample.sample_time_hours == 2.0
        assert db.get(Run, run_id).data_revision == revision + 1


@pytest.mark.integration
@pytest.mark.parametrize("predeclared", [False, True])
def test_relative_projection_matches_sql_before_and_after_origin_declaration(
    requires_postgres, client, monkeypatch, predeclared
):
    from sqlalchemy import literal, select, text

    from app.services.run_temporal_boundaries import declare_run_origin
    from tests.unit_resolution_support import prepare_catalog

    _authorize(monkeypatch)
    prepare_catalog()
    run_id = _create_run("relative projection precision")
    if predeclared:
        with SessionLocal() as db:
            declare_run_origin(db, db.get(Run, run_id), T0)
            db.commit()
    hours = [-9961.823156372362, -0.0000000001388888888888889, 3776.1851204543054]
    payload = _upload(
        client, run_id=run_id, filename="projection.csv",
        content="Time (h),OD 600,Glucose (mystery),Glucose (RPM)\n"
        + "".join(f"{hour},0.1,30,7\n" for hour in hours),
    )
    job = _run_next_job()
    assert job.step_details["parse"]["relative_rows_projected"] == 0
    with SessionLocal() as db:
        source_id = UUID(payload["data_source_id"])
        source = db.get(DataSource, source_id)
        assert source.origin_provenance == "relative_frame"
        raw = db.query(MeasurementRaw).filter(MeasurementRaw.data_source_id == source_id).all()
        normalized = db.query(MeasurementNormalized).filter(
            MeasurementNormalized.data_source_id == source_id
        ).all()
        curated = db.query(Measurement).filter(Measurement.run_id == run_id).all()
        assert len(raw) == len(normalized) == 9
        assert len(curated) == 3
        assert {row.unit_resolution for row in normalized} >= {"explicit_unresolved", "incompatible"}
        for row in [*raw, *normalized, *curated]:
            expected = db.scalar(
                select(literal(T0) + literal(row.time_hours) * text("INTERVAL '1 hour'"))
            )
            assert row.ts_utc == (expected if predeclared else None)
        assert all(
            row.time_source == ("projected" if predeclared else "export")
            for row in [*normalized, *curated]
        )
        assert all(row.timezone is None for row in normalized)

        next_origin = T0 + timedelta(days=1)
        declare_run_origin(db, db.get(Run, run_id), next_origin)
        db.commit()
        for row in [*raw, *normalized, *curated]:
            expected = db.scalar(
                select(literal(next_origin) + literal(row.time_hours) * text("INTERVAL '1 hour'"))
            )
            assert row.ts_utc == expected
        assert all(row.time_source == "projected" for row in [*normalized, *curated])


RELATIVE_DUPLICATE_CSV = "Time (h),OD 600\n0,0.1\n0.5,0.2\n0.5,0.3\n"


def _declare_origin(client, run_id: UUID, origin: datetime) -> None:
    response = client.patch(
        f"/api/runs/{run_id}",
        json={"origin_ts_utc": origin.isoformat()},
        headers={"X-Api-Key": API_KEY, "Idempotency-Key": f"declare-{run_id}-{origin:%s}"},
    )
    assert response.status_code == 200, response.text


def _relative_duplicate_layers(db, source_id: UUID, run_id: UUID) -> dict[str, list[tuple]]:
    raw = (
        db.query(MeasurementRaw)
        .filter(MeasurementRaw.data_source_id == source_id)
        .order_by(MeasurementRaw.row_index)
    )
    normalized = (
        db.query(MeasurementNormalized)
        .filter(MeasurementNormalized.data_source_id == source_id)
        .order_by(MeasurementNormalized.time_hours, MeasurementNormalized.value_numeric)
    )
    curated = (
        db.query(Measurement)
        .filter(Measurement.run_id == run_id)
        .order_by(Measurement.time_hours, Measurement.value_numeric)
    )
    return {
        "raw": [(row.time_hours, row.ts_utc) for row in raw],
        "normalized": [
            (
                row.value_numeric,
                row.ts_utc,
                row.time_source,
                [flag["rule"] for flag in row.validation_flags or []],
            )
            for row in normalized
        ],
        "curated": [
            (row.value_numeric, row.ts_utc, row.time_source, row.quality) for row in curated
        ],
    }


def _projected_duplicates(origin: datetime) -> dict[str, list[tuple]]:
    first, repeated = origin, origin + timedelta(minutes=30)
    return {
        "raw": [(0.0, first), (0.5, repeated), (0.5, repeated)],
        "normalized": [
            (0.1, first, "projected", []),
            (0.2, repeated, "projected", ["duplicate_timestamp"]),
            (0.3, repeated, "projected", ["duplicate_timestamp"]),
        ],
        "curated": [
            (0.1, first, "projected", "good"),
            (0.2, repeated, "projected", "suspect"),
            (0.3, repeated, "projected", "suspect"),
        ],
    }


@pytest.mark.integration
def test_relative_duplicates_ingest_and_reprocess_under_a_declared_origin(
    requires_postgres, client, monkeypatch
):
    """A projected instant is not a source instant, so it carries no uniqueness."""
    _authorize(monkeypatch)
    run_id = _create_run("declared origin before relative duplicates")
    _declare_origin(client, run_id, T0)
    payload = _upload(
        client, run_id=run_id, filename="relative-duplicates.csv", content=RELATIVE_DUPLICATE_CSV
    )
    _run_next_job()

    source_id = UUID(payload["data_source_id"])
    with SessionLocal() as db:
        assert _relative_duplicate_layers(db, source_id, run_id) == _projected_duplicates(T0)
        enqueue_reprocess_job(db, data_source_id=str(source_id), actor="run-origin-test")
        db.commit()

    _run_next_job()
    with SessionLocal() as db:
        assert _relative_duplicate_layers(db, source_id, run_id) == _projected_duplicates(T0)


@pytest.mark.integration
def test_declaring_and_redeclaring_an_origin_keeps_relative_duplicates(
    requires_postgres, client, monkeypatch
):
    _authorize(monkeypatch)
    run_id = _create_run("relative duplicates before origin")
    payload = _upload(
        client, run_id=run_id, filename="relative-duplicates.csv", content=RELATIVE_DUPLICATE_CSV
    )
    _run_next_job()
    source_id = UUID(payload["data_source_id"])
    with SessionLocal() as db:
        unanchored = _relative_duplicate_layers(db, source_id, run_id)
    assert unanchored["curated"] == [
        (0.1, None, "export", "good"),
        (0.2, None, "export", "suspect"),
        (0.3, None, "export", "suspect"),
    ]

    _declare_origin(client, run_id, T0)
    with SessionLocal() as db:
        assert _relative_duplicate_layers(db, source_id, run_id) == _projected_duplicates(T0)

    later = datetime(2025, 1, 2, 8, tzinfo=UTC)
    _declare_origin(client, run_id, later)
    with SessionLocal() as db:
        assert _relative_duplicate_layers(db, source_id, run_id) == _projected_duplicates(later)


@pytest.mark.integration
def test_an_absolute_instant_stays_unique_within_its_acquisition(
    requires_postgres, client, monkeypatch
):
    _authorize(monkeypatch)
    run_id = _create_run("absolute instant identity")
    _upload(client, run_id=run_id, filename="absolute.csv", content=_timestamp_csv(0))
    _run_next_job()

    with SessionLocal() as db:
        original = (
            db.query(Measurement)
            .filter(Measurement.run_id == run_id)
            .order_by(Measurement.ts_utc)
            .first()
        )
        assert (original.ts_utc, original.time_source) == (T0, "export")
        db.add(
            Measurement(
                workspace_id=original.workspace_id,
                run_id=run_id,
                acquisition_id=original.acquisition_id,
                observation_origin=original.observation_origin,
                measurement_type_id=original.measurement_type_id,
                ingestion_job_id=original.ingestion_job_id,
                time_hours=original.time_hours,
                ts_utc=original.ts_utc,
                value_numeric=0.99,
            )
        )
        with pytest.raises(
            IntegrityError, match="uq_measurements_generation_acquisition_metric_instant"
        ):
            db.flush()


@pytest.mark.integration
def test_a_database_error_during_ingestion_is_recorded_as_itself(
    requires_postgres, client, monkeypatch
):
    """The failure audit must not run in the aborted transaction and mask the cause."""
    def divide_by_zero(self, job, data_source):
        self._db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(IngestionPipeline, "_publish_run_time_axis", divide_by_zero)
    _authorize(monkeypatch)
    run_id = _create_run("database error during ingestion")
    payload = _upload(
        client, run_id=run_id, filename="database-error.csv", content=RELATIVE_DUPLICATE_CSV
    )
    with SessionLocal() as db:
        with pytest.raises(DataError, match="division by zero"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    with SessionLocal() as db:
        job = db.get(IngestionJob, UUID(payload["job_id"]))
        assert (job.status, job.last_error_type) == ("pending", "DataError")
        assert job.error_detail["code"] == "ingestion_worker_failed"
        assert "division by zero" in job.last_error_message
        assert db.query(Measurement).filter(Measurement.run_id == run_id).count() == 0
