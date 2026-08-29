"""PostgreSQL proof for lease recovery and generation replay boundaries."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    AuditAction,
    AuditLog,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    Run,
    TargetType,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.workers.ingestion import IngestionWorker, enqueue_ingestion_job


@pytest.mark.integration
@pytest.mark.parametrize("crash_after", ["raw", "normalized", "curated", "audit"])
def test_crash_boundaries_replay_to_one_complete_generation(
    guarded_database,
    crash_after: str,
):
    """Every staged crash rolls back, then the same generation replays exactly once."""
    engine = create_engine(guarded_database.database_url)
    run_id = uuid4()
    source_id = uuid4()
    metric_id = uuid4()
    try:
        with Session(engine) as db:
            db.add(
                Run(
                    id=run_id,
                    workspace_id=LEGACY_QUARANTINE_ID,
                    name=f"worker-recovery-{crash_after}",
                    status="draft",
                    timezone="UTC",
                )
            )
            db.add(
                MeasurementType(
                    id=metric_id,
                    code=f"worker_recovery_{crash_after}",
                    name=f"Worker recovery {crash_after}",
                    current_version=1,
                )
            )
            db.flush()
            db.add(
                DataSource(
                    id=source_id,
                    workspace_id=LEGACY_QUARANTINE_ID,
                    run_id=run_id,
                    source_type="csv_upload",
                    source_name="recovery.csv",
                    checksum=f"recovery-{crash_after}",
                )
            )
            db.commit()
            job = enqueue_ingestion_job(
                db,
                file_path="/retained/recovery.csv",
                data_source_id=str(source_id),
                run_id=str(run_id),
                timezone_name="UTC",
                actor="recovery-test",
                workspace_id=LEGACY_QUARANTINE_ID,
            )
            job_id = job.id

            class CrashPipeline:
                boundary: str | None = crash_after

                def __init__(self, pipeline_db: Session):
                    self.db = pipeline_db

                def run(self, **kwargs):
                    current_job = kwargs["job"]
                    raw_id = uuid5(NAMESPACE_URL, f"{current_job.id}:raw")
                    normalized_id = uuid5(NAMESPACE_URL, f"{current_job.id}:normalized")
                    curated_id = uuid5(NAMESPACE_URL, f"{current_job.id}:curated")
                    self.db.add(
                        MeasurementRaw(
                            id=raw_id,
                            job_id=current_job.id,
                            data_source_id=source_id,
                            row_index=1,
                            column_name="OD 600",
                            time_hours=0.0,
                            value_raw="0.1",
                            value_numeric=0.1,
                        )
                    )
                    self.db.flush()
                    self._crash("raw")
                    self.db.add(
                        MeasurementNormalized(
                            id=normalized_id,
                            raw_measurement_id=raw_id,
                            job_id=current_job.id,
                            data_source_id=source_id,
                            measurement_type_id=metric_id,
                            measurement_type_version=1,
                            time_hours=0.0,
                            time_source="export",
                            value_numeric=0.1,
                            original_value=0.1,
                            quality="good",
                        )
                    )
                    self.db.flush()
                    self._crash("normalized")
                    self.db.add(
                        Measurement(
                            id=curated_id,
                            workspace_id=LEGACY_QUARANTINE_ID,
                            run_id=run_id,
                            measurement_type_id=metric_id,
                            measurement_type_version=1,
                            time_hours=0.0,
                            value_numeric=0.1,
                            quality="good",
                            normalized_measurement_id=normalized_id,
                            ingestion_job_id=current_job.id,
                        )
                    )
                    self.db.flush()
                    self._crash("curated")
                    log_event(
                        self.db,
                        ctx=AuditContext.from_worker(
                            "recovery-worker", job_id=current_job.id
                        ),
                        action=AuditAction.INGEST,
                        target_type=TargetType.INGESTION_JOB,
                        target_id=str(current_job.id),
                        after={"stage": "complete"},
                        workspace_id=LEGACY_QUARANTINE_ID,
                        idempotency_key=f"{current_job.id}:generation-complete",
                    )
                    self.db.flush()
                    self._crash("audit")
                    current_job.status = "completed"
                    current_job.current_step = "complete"
                    current_job.completed_at = datetime.now(timezone.utc)
                    return current_job

                def _crash(self, stage: str) -> None:
                    if self.boundary == stage:
                        raise RuntimeError(f"crash after {stage}")

            with pytest.raises(RuntimeError, match=f"crash after {crash_after}"):
                IngestionWorker(
                    db,
                    pipeline_cls=CrashPipeline,
                    worker_id="worker-a",
                ).run_once()

        with Session(engine) as db:
            failed_attempt = db.get(IngestionJob, job_id)
            assert failed_attempt is not None
            assert failed_attempt.status == "pending"
            assert failed_attempt.failure_kind == "transient"
            assert failed_attempt.job_attempt == 1
            assert db.scalars(
                select(MeasurementRaw).where(MeasurementRaw.job_id == job_id)
            ).all() == []
            assert db.scalars(
                select(MeasurementNormalized).where(
                    MeasurementNormalized.job_id == job_id
                )
            ).all() == []
            assert db.scalars(
                select(Measurement).where(Measurement.ingestion_job_id == job_id)
            ).all() == []
            assert db.scalars(
                select(AuditLog).where(
                    AuditLog.idempotency_key == f"{job_id}:generation-complete"
                )
            ).all() == []
            failed_attempt.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
            CrashPipeline.boundary = None
            completed = IngestionWorker(
                db,
                pipeline_cls=CrashPipeline,
                worker_id="worker-b",
            ).run_once()
            assert completed is not None

        with Session(engine) as db:
            recovered = db.get(IngestionJob, job_id)
            assert recovered is not None
            assert recovered.status == "completed"
            assert recovered.job_attempt == 2
            assert len(
                db.scalars(
                    select(MeasurementRaw).where(MeasurementRaw.job_id == job_id)
                ).all()
            ) == 1
            assert len(
                db.scalars(
                    select(MeasurementNormalized).where(
                        MeasurementNormalized.job_id == job_id
                    )
                ).all()
            ) == 1
            assert len(
                db.scalars(
                    select(Measurement).where(Measurement.ingestion_job_id == job_id)
                ).all()
            ) == 1
            audit_rows = db.scalars(select(AuditLog).order_by(AuditLog.id)).all()
            logical_events = [
                row
                for row in audit_rows
                if row.idempotency_key == f"{job_id}:generation-complete"
            ]
            assert len(logical_events) == 1
            for previous, current in zip(audit_rows, audit_rows[1:], strict=False):
                assert current.prev_hash == previous.row_hash
    finally:
        engine.dispose()
