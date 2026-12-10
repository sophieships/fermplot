"""An assay row's sample hours must agree with its timestamp on the run origin (#1348)."""

from datetime import UTC, datetime

import pytest

from app.db.database import SessionLocal
from app.models.domain import AssayResult, IngestionJob, Run, Sample
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.services.sample_writes import create_sample
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import create_run, ingest, prepare_ingest_env, upload

HEADER = "sample_code,analyte,value,unit,sample_time_hours,sample_timestamp\n"


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _run(name: str, origin: datetime | None, kind: str = "declared") -> str:
    run_id = create_run(name)
    if origin is not None:
        with SessionLocal() as db:
            run = db.get_one(Run, run_id)
            run.origin_ts_utc = origin
            run.origin_kind = kind
            db.commit()
    return run_id


def _stored(run_id: str) -> tuple[list[tuple[float | None, datetime | None]], int]:
    with SessionLocal() as db:
        samples = db.query(Sample).filter(Sample.run_id == run_id).all()
        results = db.query(AssayResult).filter(AssayResult.run_id == run_id).count()
        return [(sample.sample_time_hours, sample.sample_ts_utc) for sample in samples], results


@pytest.mark.integration
def test_a_row_whose_hours_and_timestamp_disagree_refuses_the_file(ingest_env, client):
    run_id = _run("assay-time-inconsistent", datetime(2026, 7, 1, tzinfo=UTC))
    response = upload(
        client,
        ingest_env,
        "assay-time-inconsistent.csv",
        HEADER + "S0,glucose,1.0,g/L,0,2026-07-01T00:00:00Z\n"
        "S1,glucose,1.0,g/L,2,2026-07-01T05:00:00Z\n",
        run_id,
        file_kind="assay",
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    with SessionLocal() as db:
        with pytest.raises(CodedIngestionInputError, match="Row 3: sample_timestamp"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": ingest_env}).json()
    assert detail["error_code"] == "time_inconsistent"
    assert detail["current_step"] == "assay_ingest"
    assert detail["safe_error_message"] == (
        "Row 3, column 'sample_time_hours': 2.0 h, but its timestamp is 5.0 h after the run origin."
    )
    with SessionLocal() as db:
        job = db.get_one(IngestionJob, job_id)
        assert {
            key: job.error_detail[key]
            for key in ("row", "sample_code", "value", "sample_timestamp", "timestamp_hours")
        } == {
            "row": 3,
            "sample_code": "S1",
            "value": 2.0,
            "sample_timestamp": "2026-07-01T05:00:00+00:00",
            "timestamp_hours": 5.0,
        }
    assert _stored(run_id) == ([], 0)


def _refused(client, auth: str, run_id: str, filename: str, csv: str) -> dict:
    response = upload(client, auth, filename, csv, run_id, file_kind="assay")
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        with pytest.raises(CodedIngestionInputError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
    return client.get(
        f"/api/ingestions/{response.json()['job_id']}", headers={"Authorization": auth}
    ).json()


@pytest.mark.integration
def test_hours_and_timestamp_from_different_rows_of_one_sample_must_agree(ingest_env, client):
    run_id = _run("assay-time-merged", datetime(2026, 7, 1, tzinfo=UTC))
    detail = _refused(
        client,
        ingest_env,
        run_id,
        "assay-time-merged.csv",
        HEADER + "S1,glucose,1.0,g/L,2,\nS1,lactate,0.5,g/L,,2026-07-01T05:00:00Z\n",
    )

    assert detail["error_code"] == "time_inconsistent"
    assert detail["safe_error_message"] == (
        "Row 2, column 'sample_time_hours': 2.0 h, but its timestamp is 5.0 h after the run origin."
    )
    assert _stored(run_id) == ([], 0)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("timestamp", "completed"),
    [("2026-07-01T00:30:00Z", False), ("2026-07-02T00:00:00Z", True)],
)
def test_a_timestamp_filled_onto_a_sample_with_hours_must_agree_with_them(
    ingest_env, client, timestamp, completed
):
    run_id = _run(f"assay-time-fill-{completed}", datetime(2026, 7, 1, tzinfo=UTC))
    with SessionLocal() as db:
        create_sample(
            db,
            run_id=run_id,
            run_origin=datetime(2026, 7, 1, tzinfo=UTC),
            sample_code="S1",
            sample_time_hours=24.0,
        )
        db.commit()
    csv = HEADER + f"S1,glucose,1.0,g/L,,{timestamp}\n"

    if completed:
        detail = ingest(client, ingest_env, "assay-time-fill.csv", csv, run_id, file_kind="assay")
        assert detail["status"] == "completed", detail
        assert _stored(run_id) == ([(24.0, datetime(2026, 7, 2, tzinfo=UTC))], 1)
    else:
        detail = _refused(client, ingest_env, run_id, "assay-time-fill.csv", csv)
        assert detail["error_code"] == "time_inconsistent"
        assert detail["safe_error_message"] == (
            "Row 2, column 'sample_time_hours': 24.0 h, but its timestamp is 0.5 h "
            "after the run origin."
        )
        assert _stored(run_id) == ([(24.0, None)], 0)


@pytest.mark.integration
def test_a_row_whose_hours_match_its_timestamp_is_stored_at_those_hours(ingest_env, client):
    run_id = _run("assay-time-consistent", datetime(2026, 7, 1, tzinfo=UTC))
    detail = ingest(
        client,
        ingest_env,
        "assay-time-consistent.csv",
        HEADER + "S1,glucose,1.0,g/L,5,2026-07-01T05:00:00Z\n",
        run_id,
        file_kind="assay",
    )

    assert detail["status"] == "completed", detail
    assert _stored(run_id) == ([(5.0, datetime(2026, 7, 1, 5, tzinfo=UTC))], 1)


@pytest.mark.integration
@pytest.mark.parametrize(("kind", "hours"), [("declared", "5.0004"), ("derived", "2")])
def test_a_stored_sample_takes_the_hours_of_its_timestamp(ingest_env, client, kind, hours):
    run_id = _run(f"assay-time-placed-{kind}", datetime(2026, 7, 1, tzinfo=UTC), kind)
    detail = ingest(
        client,
        ingest_env,
        "assay-time-placed.csv",
        HEADER + f"S1,glucose,1.0,g/L,{hours},2026-07-01T05:00:00Z\n",
        run_id,
        file_kind="assay",
    )

    assert detail["status"] == "completed", detail
    assert _stored(run_id) == ([(5.0, datetime(2026, 7, 1, 5, tzinfo=UTC))], 1)


@pytest.mark.integration
def test_both_time_columns_on_a_run_without_an_origin_are_stored_as_supplied(ingest_env, client):
    run_id = _run("assay-time-no-origin", None)
    detail = ingest(
        client,
        ingest_env,
        "assay-time-no-origin.csv",
        HEADER + "S1,glucose,1.0,g/L,2,2026-07-01T05:00:00Z\n",
        run_id,
        file_kind="assay",
    )

    assert detail["status"] == "completed", detail
    assert _stored(run_id) == ([(2.0, datetime(2026, 7, 1, 5, tzinfo=UTC))], 1)
