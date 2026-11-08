"""Shared plain-upload setup, requests and durable-state readers."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session
import pytest

from app.api.endpoints import upload
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    DataSource,
    IngestionJob,
    RetainedStorageCapacity,
    Run,
    ScientificStorageReservation,
    TargetType,
    UploadedFile,
)
from tests.unit_resolution_support import keyed

PLAIN_CSV = b"Time (h),OD 600\n0,0.1\n1,0.2\n"
NAIVE_CSV = b"Timestamp,OD 600\n2025-01-15T08:00:00,0.10\n2025-01-15T09:00:00,0.25\n"
QUEUE_MODELS = (UploadedFile, Run, DataSource, IngestionJob)


@pytest.fixture
def uploads(planning, monkeypatch, tmp_path):
    """Yield the planning client and engine with uploads stored under ``tmp_path``."""
    client, engine, actor = planning
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    return client, engine, actor


def _plain_upload(client, *, content=PLAIN_CSV, filename="plain.csv", headers=None, **data):
    return client.post(
        "/api/upload",
        headers=keyed({}) if headers is None else headers,
        data={"timezone": "UTC", **data},
        files={"file": (filename, content, "text/csv")},
    )


def _upload_capacity(engine, tmp_path, *, minimum_free_bytes=0):
    with Session(engine) as db:
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=minimum_free_bytes,
                measurement_digest="a" * 64,
            )
        )
        db.commit()


def _new_run(engine, *, workspace_id=DEVELOPMENT_SANDBOX_ID, timezone="UTC"):
    with Session(engine) as db:
        run = Run(workspace_id=workspace_id, name="Attach target", status="completed", timezone=timezone)
        db.add(run)
        db.commit()
        return str(run.id)


def _row_counts(engine, models=QUEUE_MODELS):
    with Session(engine) as db:
        return {model.__name__: db.query(model).count() for model in models}


def _upload_audits(engine):
    with Session(engine) as db:
        return sorted(
            (row.action, row.target_type, row.target_id)
            for row in db.query(AuditLog).filter(
                AuditLog.target_type.in_((TargetType.RUN, TargetType.UPLOAD))
            )
        )


def _reservation_states(engine):
    with Session(engine) as db:
        return [
            row.state
            for row in db.query(ScientificStorageReservation).order_by(
                ScientificStorageReservation.created_at
            )
        ]


def _job(engine, job_id):
    with Session(engine) as db:
        return db.get(IngestionJob, UUID(job_id))


def _stored_files(tmp_path):
    return sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*"))


def _receipts(engine, operation="uploads.create"):
    with Session(engine) as db:
        return sorted(
            (row.status_code, row.result_kind, str(row.result_id))
            for row in db.query(CommandReceipt).filter_by(operation=operation)
        )


def _finish_job(engine, job_id):
    with Session(engine) as db:
        job = db.get(IngestionJob, UUID(str(job_id)))
        job.status = "running"
        db.flush()
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        db.commit()


def backdate_ingestion_job(engine, job_id, column: str) -> None:
    """Put one deadline column of the job a second behind the database clock."""
    assert column in {"available_at", "lease_expires_at"}
    with Session(engine) as db:
        db.execute(
            text(
                f"UPDATE ingestion_jobs SET {column} = statement_timestamp()"
                " - interval '1 second' WHERE id = :id"
            ),
            {"id": job_id},
        )
        db.commit()
