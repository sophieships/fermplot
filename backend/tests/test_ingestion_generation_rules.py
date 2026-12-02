"""PostgreSQL rules on an ingestion generation's status and on its job."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from psycopg.errors import CheckViolation
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import DataSource, IngestionJob, Job, Run, UploadedFile, Workspace
from app.services.initiating_authority import host_operator
from app.services.jobs import NewJob, enqueue_unreceipted

pytestmark = pytest.mark.integration


def _seed_source(engine) -> UUID:
    run_id, source_id, uploaded_file_id = uuid4(), uuid4(), uuid4()
    with Session(engine) as db:
        db.add(
            Run(
                id=run_id,
                workspace_id=LEGACY_QUARANTINE_ID,
                name="lifecycle-constraints",
                status="draft",
                timezone="UTC",
            )
        )
        db.flush()
        db.add(
            UploadedFile(
                id=uploaded_file_id,
                workspace_id=LEGACY_QUARANTINE_ID,
                filename="lifecycle.csv",
                file_path="/tmp/lifecycle.csv",
                file_size=1,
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
                source_name="lifecycle.csv",
                checksum=f"lifecycle-{uuid4()}",
            )
        )
        db.commit()
    return source_id


_INSERT_JOB = text(
    """
    INSERT INTO ingestion_jobs (id, data_source_id, status, completed_at)
    VALUES (:id, :data_source_id, :status, :completed_at)
    """
)


def _job_values(source_id: UUID, **overrides) -> dict[str, object]:
    values: dict[str, object] = {
        "id": uuid4(),
        "data_source_id": source_id,
        "status": "pending",
        "completed_at": None,
    }
    values.update(overrides)
    return values


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"status": "archived"}, "chk_ingestion_jobs_status"),
        ({"status": ""}, "chk_ingestion_jobs_status"),
        (
            {"status": "failed", "completed_at": None},
            "chk_ingestion_jobs_terminal_completed_at",
        ),
        (
            {"status": "completed", "completed_at": None},
            "chk_ingestion_jobs_terminal_completed_at",
        ),
        (
            {"status": "dead_letter", "completed_at": None},
            "chk_ingestion_jobs_terminal_completed_at",
        ),
    ],
)
def test_direct_sql_cannot_write_an_impossible_lifecycle_state(
    guarded_database,
    overrides: dict[str, object],
    constraint: str,
) -> None:
    engine = create_engine(guarded_database.migration_database_url)
    try:
        source_id = _seed_source(engine)
        with engine.connect() as conn:
            with pytest.raises(DBAPIError) as exc_info:
                conn.execute(_INSERT_JOB, _job_values(source_id, **overrides))
            assert isinstance(exc_info.value.orig, CheckViolation)
            assert constraint in str(exc_info.value.orig)
    finally:
        engine.dispose()


def test_an_inline_running_generation_without_a_job_is_a_legal_state(guarded_database) -> None:
    """IngestionPipeline run directly, as the corpus loader runs it, writes this row."""
    engine = create_engine(guarded_database.migration_database_url)
    try:
        source_id = _seed_source(engine)
        inline = _job_values(source_id, status="running")
        with engine.connect() as conn:
            conn.execute(_INSERT_JOB, inline)
            conn.commit()
            assert (
                conn.execute(
                    text("SELECT status FROM ingestion_jobs WHERE id = :id"),
                    {"id": inline["id"]},
                ).scalar_one()
                == "running"
            )
    finally:
        engine.dispose()


def _queue(engine, source_id: UUID, workspace_id: UUID = LEGACY_QUARANTINE_ID) -> UUID:
    with Session(engine) as db:
        generation = IngestionJob(
            id=uuid4(), data_source_id=source_id, status="pending", step_details={}
        )
        db.add(generation)
        db.flush()
        enqueue_unreceipted(
            db,
            host_operator("tester", workspace_id),
            NewJob(kind="ingestion", max_attempts=5, id=generation.id),
        )
        db.commit()
        return generation.id


def test_a_generation_cannot_commit_a_status_its_job_disagrees_with(guarded_database) -> None:
    owner = create_engine(guarded_database.migration_database_url)
    engine = create_engine(guarded_database.database_url)
    try:
        job_id = _queue(owner, _seed_source(owner))
        with engine.connect() as conn:
            conn.execute(
                text("UPDATE ingestion_jobs SET status = 'running' WHERE id = :id"),
                {"id": job_id},
            )
            with pytest.raises(DBAPIError) as exc_info:
                conn.commit()
            assert isinstance(exc_info.value.orig, CheckViolation)
            assert "is queued while its generation is running" in str(exc_info.value.orig)
        with engine.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT status FROM ingestion_jobs WHERE id = :id"), {"id": job_id}
                ).scalar_one()
                == "pending"
            )
    finally:
        engine.dispose()
        owner.dispose()


def test_an_ingestion_job_outside_its_sources_workspace_is_refused(guarded_database) -> None:
    owner = create_engine(guarded_database.migration_database_url)
    try:
        source_id = _seed_source(owner)
        with Session(owner) as db:
            elsewhere = Workspace(id=uuid4(), slug=str(uuid4()), name="Elsewhere")
            db.add(elsewhere)
            db.commit()
            elsewhere_id = elsewhere.id
        with pytest.raises(DBAPIError) as exc_info:
            _queue(owner, source_id, elsewhere_id)
        assert isinstance(exc_info.value.orig, CheckViolation)
        assert "is not in its source's workspace" in str(exc_info.value.orig)
    finally:
        owner.dispose()


def test_deleting_a_generation_deletes_its_job(guarded_database) -> None:
    owner = create_engine(guarded_database.migration_database_url)
    try:
        job_id = _queue(owner, _seed_source(owner))
        with owner.begin() as connection:
            connection.execute(text("DELETE FROM ingestion_jobs WHERE id = :id"), {"id": job_id})
            assert (
                connection.execute(select(Job.id).where(Job.id == job_id)).scalar_one_or_none()
                is None
            )
    finally:
        owner.dispose()
