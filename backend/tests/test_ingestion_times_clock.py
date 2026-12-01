"""An ingestion job's start and completion times come from the database clock."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db.database import SessionLocal
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import AuditLog, CurationAction, DataSource, IngestionJob
from app.services.curation_errors import RemapMetricError
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import enqueue_ingestion_job
from tests.response_fixtures import skewed_application_clock
from tests.test_ingestion_worker_lease import (
    _enqueue_timeseries_job,
    _seed_source,
    _write_timeseries,
)
from tests.test_queued_remap import REMAP, _accepted, _fault
from tests.test_queued_remap import remap_env as remap_env
from tests.unit_resolution_support import keyed, run_ingestion_worker

pytestmark = [pytest.mark.core, pytest.mark.integration]

SKEW = timedelta(hours=1)


@pytest.fixture
def ingestion(guarded_database, tmp_path: Path, monkeypatch):
    """Yield an engine and a queued timeseries job whose pipeline runs on a skewed host clock."""
    csv_path = tmp_path / "clock.csv"
    _write_timeseries(csv_path)
    run_id, source_id, job_id = _enqueue_timeseries_job(
        guarded_database.database_url, csv_path, "clock"
    )
    engine = create_engine(guarded_database.database_url)
    skewed_application_clock(monkeypatch, skew=SKEW)
    yield engine, csv_path, run_id, source_id, job_id
    engine.dispose()


def _now(db: Session) -> datetime:
    return db.scalar(select(func.clock_timestamp()))


def _run(pipeline, entry, csv_path, run_id, source_id, job=None):
    common = dict(actor="clock-test", job=job, workspace_id=LEGACY_QUARANTINE_ID)
    if entry == "reprocess":
        return pipeline.reprocess(data_source_id=str(source_id), **common)
    return getattr(pipeline, entry)(
        file_path=str(csv_path),
        data_source_id=str(source_id),
        run_id=str(run_id),
        timezone="UTC",
        **common,
    )


def _snapshots(db: Session, job_id) -> list[dict]:
    return [
        row.after_json
        for row in db.scalars(
            select(AuditLog).where(AuditLog.target_id == str(job_id)).order_by(AuditLog.id)
        )
    ]


def _assert_audited(db: Session, job: IngestionJob) -> None:
    after = _snapshots(db, job.id)[-1]
    assert after["status"] == job.status
    assert after["started_at"] == (job.started_at.isoformat() if job.started_at else None)
    assert after["completed_at"] == job.completed_at.isoformat()


def test_a_new_job_starts_and_completes_on_the_database_clock(ingestion):
    engine, csv_path, *_ = ingestion
    source_id = _seed_source(engine)
    with Session(engine) as db:
        source = db.get_one(DataSource, source_id)
        source.checksum = sha256_hex(csv_path.read_bytes())
        run_id = source.run_id
        before = _now(db)
        job = _run(IngestionPipeline(db), "run", csv_path, run_id, source_id)
        db.commit()
        after = _now(db)
        job = db.get_one(IngestionJob, job.id)

        assert job.status == "completed"
        assert before <= job.started_at <= job.completed_at <= after
        _assert_audited(db, job)


@pytest.mark.parametrize("entry", ["run", "run_assay", "reprocess"])
def test_a_failed_attempt_starts_and_completes_on_the_database_clock(ingestion, entry):
    engine, csv_path, run_id, source_id, job_id = ingestion
    csv_path.unlink()
    with Session(engine) as db:
        before = _now(db)
        with pytest.raises(FileNotFoundError):
            _run(
                IngestionPipeline(db),
                entry,
                csv_path,
                run_id,
                source_id,
                job=db.get_one(IngestionJob, job_id),
            )
        db.commit()
        after = _now(db)
        job = db.get_one(IngestionJob, job_id)

        assert job.status == "failed"
        assert before <= job.started_at <= job.completed_at <= after
        _assert_audited(db, job)


def test_a_superseded_job_completes_on_the_database_clock(ingestion):
    engine, csv_path, run_id, source_id, job_id = ingestion
    with Session(engine) as db:
        _run(
            IngestionPipeline(db),
            "run",
            csv_path,
            run_id,
            source_id,
            job=db.get_one(IngestionJob, job_id),
        )
        db.commit()
        duplicate = enqueue_ingestion_job(
            db,
            file_path=str(csv_path),
            data_source_id=str(source_id),
            run_id=str(run_id),
            timezone_name="UTC",
            actor="clock-test",
            workspace_id=LEGACY_QUARANTINE_ID,
        )
        duplicate.status = "running"
        db.commit()
        before = _now(db)
        _run(IngestionPipeline(db), "run", csv_path, run_id, source_id, job=duplicate)
        db.commit()
        after = _now(db)
        job = db.get_one(IngestionJob, duplicate.id)

        assert job.status == "superseded"
        assert before <= job.completed_at <= after
        _assert_audited(db, job)


def test_a_failed_remap_records_its_job_completion_on_the_database_clock(remap_env, monkeypatch):
    skewed_application_clock(monkeypatch, skew=SKEW)
    job_id = _accepted(
        remap_env.client.post(remap_env.remap_path, json=REMAP, headers=keyed(remap_env.headers))
    )
    with SessionLocal() as db:
        before = _now(db)
    with monkeypatch.context() as fault:
        _fault(fault, "runtime", job_id)
        with pytest.raises(RemapMetricError):
            run_ingestion_worker()
    with SessionLocal() as db:
        after = _now(db)
        failed = db.query(CurationAction).filter(CurationAction.status == "failed").one()
        completed = failed.after_state["reprocess_job"]["completed_at"]
        assert before <= datetime.fromisoformat(completed) <= after
