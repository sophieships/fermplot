"""PostgreSQL proof for lease recovery and generation replay boundaries."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.api.endpoints import ingestion as ingestion_endpoint
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    Acquisition,
    AcquisitionSourceSegment,
    AuditAction,
    AuditLog,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    Run,
    TargetType,
    UploadedFile,
    Workspace,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.initiating_authority import host_operator
from app.services.jobs import NewJob, enqueue_unreceipted
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND, IngestionWorker, enqueue_ingestion_job
from tests.ingestion_job_fixtures import expire_ingestion_lease, make_ingestion_job_due
from tests.response_fixtures import skewed_application_clock


@pytest.mark.integration
@pytest.mark.parametrize("crash_after", ["segment", "channel", "audit"])
def test_crash_boundaries_replay_to_one_complete_generation(
    guarded_database,
    crash_after: str,
):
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
                host_operator("tester", LEGACY_QUARANTINE_ID),
                file_path="/retained/recovery.csv",
                data_source_id=str(source_id),
                run_id=str(run_id),
                timezone_name="UTC",
                actor="recovery-test",
            )
            job_id = job.id

            class CrashPipeline:
                boundary: str | None = crash_after

                def __init__(self, pipeline_db: Session, **kwargs):
                    self.db = pipeline_db

                def run(self, **kwargs):
                    current_job = kwargs["job"]
                    acquisition_id = uuid5(NAMESPACE_URL, f"{current_job.id}:acquisition")
                    segment_id = uuid5(NAMESPACE_URL, f"{current_job.id}:segment")
                    channel_id = uuid5(NAMESPACE_URL, f"{current_job.id}:channel")
                    source = self.db.get_one(DataSource, source_id)
                    self.db.add(
                        Acquisition(
                            id=acquisition_id,
                            workspace_id=LEGACY_QUARANTINE_ID,
                            run_id=run_id,
                            source_kind="timeseries",
                            identity_status="recorded",
                            native_origin={
                                "schema_version": 1,
                                "kind": "source_relative",
                                "data_source_id": str(source_id),
                            },
                        )
                    )
                    self.db.flush()
                    self.db.add(
                        AcquisitionSourceSegment(
                            id=segment_id,
                            workspace_id=LEGACY_QUARANTINE_ID,
                            run_id=run_id,
                            acquisition_id=acquisition_id,
                            data_source_id=source_id,
                            channel_key="OD 600",
                            channel_kind="parser_column",
                            mapping_policy="new_channel",
                            segment_metadata={
                                "schema_version": 1,
                                "kind": "whole_channel",
                                "coordinate_frame": "source_relative",
                                "parser_version": source.parser_version,
                                "timestamp_policy": source.timestamp_policy,
                                "interpretation_timezone": source.interpretation_timezone,
                            },
                        )
                    )
                    self.db.flush()
                    self._crash("segment")
                    self.db.add(
                        MeasurementChannel(
                            id=channel_id,
                            workspace_id=LEGACY_QUARANTINE_ID,
                            run_id=run_id,
                            data_source_id=source_id,
                            ingestion_job_id=current_job.id,
                            acquisition_id=acquisition_id,
                            acquisition_source_segment_id=segment_id,
                            measurement_type_id=metric_id,
                            measurement_type_version=1,
                            column_name="OD 600",
                            variable_name=f"worker_recovery_{crash_after}",
                            variable_display_name="OD 600",
                            unit_resolution="absent",
                            time_source="export",
                            point_count=1,
                            first_time_hours=0.0,
                            last_time_hours=0.0,
                            min_value=0.1,
                            max_value=0.1,
                            last_value=0.1,
                            row_index=[1],
                            time_hours=[0.0],
                            value=[0.1],
                        )
                    )
                    self.db.flush()
                    self._crash("channel")
                    log_event(
                        self.db,
                        ctx=AuditContext.from_worker("recovery-worker", job_id=current_job.id),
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
            assert (
                db.scalars(
                    select(AcquisitionSourceSegment).where(
                        AcquisitionSourceSegment.data_source_id == source_id
                    )
                ).all()
                == []
            )
            assert (
                db.scalars(
                    select(MeasurementChannel).where(MeasurementChannel.ingestion_job_id == job_id)
                ).all()
                == []
            )
            assert (
                db.scalars(
                    select(AuditLog).where(
                        AuditLog.idempotency_key == f"{job_id}:generation-complete"
                    )
                ).all()
                == []
            )
            make_ingestion_job_due(engine, job_id)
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
            assert (
                len(
                    db.scalars(
                        select(AcquisitionSourceSegment).where(
                            AcquisitionSourceSegment.data_source_id == source_id
                        )
                    ).all()
                )
                == 1
            )
            assert (
                len(
                    db.scalars(
                        select(MeasurementChannel).where(
                            MeasurementChannel.ingestion_job_id == job_id
                        )
                    ).all()
                )
                == 1
            )
            audit_rows = db.scalars(select(AuditLog).order_by(AuditLog.id)).all()
            logical_events = [
                row for row in audit_rows if row.idempotency_key == f"{job_id}:generation-complete"
            ]
            assert len(logical_events) == 1
    finally:
        engine.dispose()


def _seed_leased_job(engine, guarded_database, *, max_attempts: int):
    """Claim one generation's job and expire its lease on the database clock."""
    workspace_id = uuid4()
    job_id = uuid4()
    uploaded_file_id = uuid4()
    source_id = uuid4()
    with Session(engine) as db:
        db.add(
            Workspace(
                id=workspace_id,
                slug=f"reaper-{workspace_id.hex}",
                name="Reaper tests",
            )
        )
        db.flush()
        run = Run(
            id=uuid4(),
            workspace_id=workspace_id,
            name=f"reaper-{job_id.hex}",
            status="draft",
            timezone="UTC",
        )
        db.add(run)
        db.add(
            UploadedFile(
                id=uploaded_file_id,
                workspace_id=workspace_id,
                filename="reaper.csv",
                file_path="/nonexistent/reaper.csv",
                file_size=0,
                status="processing",
            )
        )
        db.flush()
        db.add(
            DataSource(
                id=source_id,
                workspace_id=workspace_id,
                run_id=run.id,
                uploaded_file_id=uploaded_file_id,
                source_type="csv_upload",
                source_kind="timeseries",
                source_name="reaper.csv",
                checksum=f"reaper-{job_id.hex}",
            )
        )
        db.flush()
        db.add(
            IngestionJob(
                id=job_id,
                data_source_id=source_id,
                status="pending",
                current_step="queued",
                step_details={"worker": {"kind": "ingest"}},
            )
        )
        db.flush()
        enqueue_unreceipted(
            db,
            host_operator("reaper-test", workspace_id),
            NewJob(kind="ingestion", max_attempts=max_attempts, id=job_id),
        )
        db.commit()
        claim = job_queue.claim(db, INGESTION_KIND, owner="dead-worker")
        assert claim is not None and claim.job_id == job_id
        db.get_one(IngestionJob, job_id).current_step = "parse"
        db.commit()
    expire_ingestion_lease(guarded_database, job_id)
    return workspace_id, job_id, uploaded_file_id


def _viewer(workspace_id) -> Principal:
    workspace = WorkspaceAccess(
        id=workspace_id,
        slug=f"reaper-{workspace_id.hex}",
        name="Reaper tests",
        role="viewer",
    )
    return Principal(
        id=uuid4(),
        display_name="Reaper viewer",
        principal_type="user",
        roles=["viewer"],
        workspaces=[workspace],
        active_workspace=workspace,
    )


@pytest.mark.integration
def test_an_exhausted_lease_dead_letters_with_its_code_on_both_surfaces(
    guarded_database,
):
    """#650: the reaper's own cause reaches the job resource and the upload."""
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, job_id, uploaded_file_id = _seed_leased_job(
            engine, guarded_database, max_attempts=1
        )

        with Session(engine) as db:
            assert job_queue.reap(db) == 1
            db.commit()

        with Session(engine) as db:
            job = db.get_one(IngestionJob, job_id)
            assert job.status == "dead_letter"
            assert job.failure_kind == "exhausted"
            assert job.error_detail["code"] == "attempt_lease_expired"
            assert job.error_detail["step"] == "parse"
            uploaded_file = db.get_one(UploadedFile, uploaded_file_id)
            assert uploaded_file.status == "failed"
            assert uploaded_file.upload_metadata["ingestion_error_code"] == (
                "attempt_lease_expired"
            )
            detail = inspect.unwrap(ingestion_endpoint.get_ingestion_job)(
                request=SimpleNamespace(),
                job_id=str(job_id),
                principal=_viewer(workspace_id),
                db=db,
            )
        # Both surfaces name the same cause: the metadata said the lease expired
        # while the job resource showed a null code and the generic sentence.
        assert detail.error_code == "attempt_lease_expired"
        assert detail.safe_error_message == "The worker running this ingestion stopped."
    finally:
        engine.dispose()


@pytest.mark.integration
def test_a_requeued_lease_leaves_the_upload_alone(guarded_database):
    """#650: the next attempt's cause is not hidden behind an expired lease."""
    engine = create_engine(guarded_database.database_url)
    try:
        _, job_id, uploaded_file_id = _seed_leased_job(engine, guarded_database, max_attempts=3)

        with Session(engine) as db:
            assert job_queue.reap(db) == 1
            db.commit()

        with Session(engine) as db:
            job = db.get_one(IngestionJob, job_id)
            assert job.status == "pending"
            assert job.failure_kind == "expired_lease"
            uploaded_file = db.get_one(UploadedFile, uploaded_file_id)
            assert uploaded_file.status == "processing"
            assert uploaded_file.upload_metadata is None
    finally:
        engine.dispose()


@pytest.mark.integration
def test_a_lease_past_its_database_deadline_is_reaped_while_the_application_clock_lags(
    guarded_database, monkeypatch
):
    engine = create_engine(guarded_database.database_url)
    try:
        _, job_id, _ = _seed_leased_job(engine, guarded_database, max_attempts=3)
        skewed_application_clock(monkeypatch, skew=-timedelta(hours=1))

        with Session(engine) as db:
            assert job_queue.reap(db) == 1
            db.commit()

        with Session(engine) as db:
            assert db.get_one(IngestionJob, job_id).status == "pending"
    finally:
        engine.dispose()
