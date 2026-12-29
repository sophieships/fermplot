"""Queue a timeseries ingestion, run the ingestion loop, and move a job's clock columns."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db.database import SessionLocal
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    DataSource,
    IngestionJob,
    Job,
    MeasurementChannel,
    Run,
    UploadedFile,
    Workspace,
)
from app.services.initiating_authority import host_operator
from app.workers.ingestion import INGESTION_KIND, enqueue_ingestion_job, ingestion_loop
from app.workers.job_loop import KindLoop


@pytest.fixture
def stored_source(requires_postgres):
    """Persist a run with one unread source and its running job, on an open session."""
    with SessionLocal() as db:
        workspace = Workspace(id=uuid4(), slug="pipeline-lab", name="Pipeline lab")
        db.add(workspace)
        db.flush()
        run = Run(workspace_id=workspace.id, name="Run", status="completed")
        db.add(run)
        db.flush()
        source = DataSource(
            workspace_id=workspace.id,
            run_id=run.id,
            source_kind="timeseries",
            source_type="csv_upload",
        )
        db.add(source)
        db.flush()
        job = IngestionJob(
            data_source_id=source.id,
            status="running",
            step_details={"worker": {"workspace_id": str(workspace.id)}},
        )
        db.add(job)
        db.commit()
        yield db, source, job


def ingestion_job_loop(engine, *, lease_seconds: int | None = None, **loop) -> KindLoop:
    """Return the worker's ingestion loop on ``engine``, with a shorter lease when given."""
    kind = INGESTION_KIND
    if lease_seconds is not None:
        kind = replace(kind, policy=replace(kind.policy, lease_seconds=lease_seconds))
    return ingestion_loop(engine, kind, **loop)


def make_ingestion_job_due(engine, job_id) -> None:
    """Move a queued ingestion job's earliest claim time a second behind the database clock."""
    with engine.begin() as connection:
        connection.execute(
            update(Job)
            .where(Job.id == UUID(str(job_id)), Job.state == "queued")
            .values(run_after=func.statement_timestamp() - timedelta(seconds=1))
        )


def set_ingestion_job_attempts(guarded_database, job_id, *, made: int, limit: int) -> None:
    """Give a queued ingestion job the attempt count and limit of one that has run before."""
    changed = _rewrite_job(
        guarded_database,
        job_id,
        "queued",
        "attempt_count = :made, max_attempts = :limit",
        {"made": made, "limit": limit},
    )
    assert changed == 1


def _rewrite_running_job(guarded_database, job_id, assignments: str, values: dict) -> int:
    """Update a running job's claim columns as the owner, with the jobs guard lifted."""
    return _rewrite_job(guarded_database, job_id, "running", assignments, values)


def _rewrite_job(guarded_database, job_id, state: str, assignments: str, values: dict) -> int:
    """Rewrite one job row as the owner with the jobs guard lifted.

    The row lock comes before lifting the guard, or a heartbeat that holds the row would
    deadlock with the update. It is the row and not the table, as in `backdate_row`,
    because callers rewrite a job while an attempt's transaction is still open.
    """
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '5000ms'"))
            connection.execute(
                text("SELECT 1 FROM jobs WHERE id = :id FOR NO KEY UPDATE"), {"id": job_id}
            )
            connection.execute(text("ALTER TABLE jobs DISABLE TRIGGER USER"))
            changed = connection.execute(
                text(f"UPDATE jobs SET {assignments} WHERE id = :id AND state = :state"),
                {**values, "id": job_id, "state": state},
            ).rowcount
            connection.execute(text("ALTER TABLE jobs ENABLE TRIGGER USER"))
        return changed
    finally:
        owner.dispose()


def expire_ingestion_lease(guarded_database, job_id) -> None:
    """Move a running ingestion job's claim and lease an hour back, so its lease has run out.

    The jobs guard keeps a running job's lease forward-only, and chk_jobs_deadlines keeps
    the lease after the claim, so both move together.
    """
    moved = _rewrite_running_job(
        guarded_database,
        job_id,
        "claimed_at = claimed_at - interval '1 hour',"
        " lease_expires_at = lease_expires_at - interval '1 hour'",
        {},
    )
    assert moved == 1


def steal_ingestion_lease(guarded_database, job_id, owner: str, token: UUID) -> None:
    """Hand a running ingestion job's claim to another worker, as a reassignment would."""
    stolen = _rewrite_running_job(
        guarded_database,
        job_id,
        "lease_owner = :owner, lease_token = :token,"
        " lease_expires_at = statement_timestamp() + interval '5 minutes'",
        {"owner": owner, "token": token},
    )
    assert stolen == 1


def _write_timeseries(path: Path) -> None:
    path.write_text("Time (h),Glucose (g/L),OD 600\n0,13.0,0.10\n2,15.0,0.25\n")


def _add_timeseries_source(db: Session, file_path: Path, label: str) -> tuple[UUID, UUID]:
    run_id, source_id, uploaded_file_id = uuid4(), uuid4(), uuid4()
    db.add(
        Run(
            id=run_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            name=f"lease-{label}",
            status="draft",
            timezone="UTC",
        )
    )
    db.flush()
    db.add(
        UploadedFile(
            id=uploaded_file_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            filename=file_path.name,
            file_path=file_path.name,
            file_size=file_path.stat().st_size,
            status="processing",
        )
    )
    db.flush()
    db.add(
        DataSource(
            id=source_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            uploaded_file_id=uploaded_file_id,
            source_type="csv_upload",
            source_kind="timeseries",
            source_name=file_path.name,
            checksum=sha256_hex(file_path.read_bytes()),
        )
    )
    db.commit()
    return run_id, source_id


def _enqueue_timeseries_job(
    database_url: str,
    file_path: Path,
    label: str,
) -> tuple[UUID, UUID, UUID]:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            run_id, source_id = _add_timeseries_source(db, file_path, label)
            job = enqueue_ingestion_job(
                db,
                host_operator("tester", LEGACY_QUARANTINE_ID),
                file_path=str(file_path),
                data_source_id=str(source_id),
                run_id=str(run_id),
                timezone_name="UTC",
                actor="lease-test",
            )
            db.commit()
            return run_id, source_id, job.id
    finally:
        engine.dispose()


def _generation_counts(db: Session, job_id: UUID) -> int:
    return sum(
        db.scalars(
            select(MeasurementChannel.point_count).where(
                MeasurementChannel.ingestion_job_id == job_id
            )
        ).all()
    )


def _job_row(engine, job_id: UUID) -> IngestionJob:
    with Session(engine) as db:
        job = db.get(IngestionJob, job_id)
        assert job is not None
        db.expunge(job)
        return job


def _queue_row(engine, job_id: UUID) -> Job:
    with Session(engine) as db:
        job = db.get(Job, job_id)
        assert job is not None
        db.expunge(job)
        return job
