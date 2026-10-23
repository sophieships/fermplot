"""Process-level fault injection against production ingestion pipeline writes."""

from __future__ import annotations

import multiprocessing
import hashlib
import time
from datetime import datetime, timedelta, timezone
from multiprocessing.connection import Connection
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    AuditLog,
    AssayResult,
    Sample,
    SampleImport,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MetricMapping,
    Run,
    UploadedFile,
)
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.ingestion_pipeline import CodedIngestionInputError, IngestionPipeline
from app.workers.ingestion import (
    WORKER_FATAL_EXIT_CODE,
    IngestionWorker,
    enqueue_ingestion_job,
    enqueue_assay_ingestion_job,
    enqueue_reprocess_job,
)

pytestmark = [pytest.mark.integration, pytest.mark.fault_injection]

# Bounds only the failure path. The six-worker integration lane inside Docker Desktop's
# two-CPU VM is far slower than a lone `-n 1` run, so leave headroom.
_PROCESS_TIMEOUT_SECONDS = 60
_EXPECTED_ROW_COUNT = 4
# Renewal runs at a third of this. Short enough to watch, long enough that a stall
# in the two-CPU VM does not expire the lease and fail the publication fence.
_OBSERVED_LEASE_SECONDS = 9
_LEASE_SECONDS = FAMILY_POLICIES["ingestion"].lease_seconds


def _run_worker_at_pipeline_barrier(
    database_url: str,
    worker_id: str,
    method_name: str,
    lease_seconds: int = _LEASE_SECONDS,
    control: Connection | None = None,
) -> None:
    """Run the default worker and pause after one production pipeline method."""
    assert control is not None
    engine = create_engine(database_url, connect_args={"application_name": worker_id})
    owner = IngestionWorker if method_name in {"_publish_terminal_result", "_write_attempt_state"} else IngestionPipeline
    original = getattr(owner, method_name)

    def barrier(pipeline: IngestionPipeline, *args, **kwargs):
        result = original(pipeline, *args, **kwargs)
        pipeline._db.flush()
        control.send({"event": method_name})
        if control.recv() == "fail_heartbeat":
            IngestionWorker.heartbeat = Mock(side_effect=SQLAlchemyError("renewal boom"))
            control.recv()
        return result

    setattr(owner, method_name, barrier)
    try:
        with Session(engine) as db:
            IngestionWorker(
                db,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
            ).run_once()
    finally:
        control.close()
        engine.dispose()


def _run_worker_at_rollback_barrier(
    database_url: str,
    worker_id: str,
    control: Connection,
) -> None:
    """Pause after the worker rolls science back and before it persists failure."""
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            original_rollback = db.rollback

            def rollback_barrier() -> None:
                original_rollback()
                control.send({"event": "rollback"})
                control.recv()

            db.rollback = rollback_barrier  # type: ignore[method-assign]
            IngestionWorker(
                db,
                worker_id=worker_id,
            ).run_once()
    finally:
        control.close()
        engine.dispose()


def _race_worker(
    database_url: str,
    worker_id: str,
    start: multiprocessing.synchronize.Event,
    control: Connection,
) -> None:
    """Race a production worker from a shared process start barrier."""
    engine = create_engine(database_url)
    try:
        if not start.wait(_PROCESS_TIMEOUT_SECONDS):
            control.send({"event": "error", "message": "start barrier timed out"})
            return
        with Session(engine) as db:
            result = IngestionWorker(
                db,
                worker_id=worker_id,
            ).run_once()
            control.send(
                {
                    "event": "result",
                    "job_id": str(result.id) if isinstance(result, IngestionJob) else None,
                }
            )
    except Exception as exc:
        control.send({"event": "error", "message": repr(exc)})
        raise
    finally:
        control.close()
        engine.dispose()


def _write_timeseries(path: Path) -> None:
    path.write_text(
        "Time (h),Glucose (g/L),OD 600\n"
        "0,13.0,0.10\n"
        "2,15.0,0.25\n"
    )


def _enqueue_timeseries_job(
    database_url: str,
    file_path: Path,
    label: str,
    kind: str = "timeseries",
) -> tuple[UUID, UUID, UUID]:
    engine = create_engine(database_url)
    run_id = uuid4()
    source_id = uuid4()
    uploaded_file_id = uuid4()
    try:
        with Session(engine) as db:
            db.add(
                Run(
                    id=run_id,
                    workspace_id=LEGACY_QUARANTINE_ID,
                    name=f"fault-injection-{label}",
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
                    file_path=str(file_path),
                    file_size=file_path.stat().st_size if file_path.exists() else 0,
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
                    source_kind=kind,
                    source_name=file_path.name,
                    checksum=(hashlib.sha256(file_path.read_bytes()).hexdigest()
                              if kind == "assay" else f"fi-{uuid4()}"),
                )
            )
            db.commit()
            enqueue = enqueue_assay_ingestion_job if kind == "assay" else enqueue_ingestion_job
            job = enqueue(
                db,
                file_path=str(file_path),
                data_source_id=str(source_id),
                run_id=str(run_id),
                timezone_name="UTC",
                actor="fault-injection-test",
                workspace_id=LEGACY_QUARANTINE_ID,
            )
            db.commit()
            return run_id, source_id, job.id
    finally:
        engine.dispose()


def _start_barrier_process(
    target,
    args: tuple[object, ...],
    *,
    expected_event: str,
) -> tuple[multiprocessing.Process, Connection]:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=True)
    process = context.Process(target=target, args=(*args, child))
    process.start()
    child.close()
    if not parent.poll(_PROCESS_TIMEOUT_SECONDS):
        process.kill()
        process.join(_PROCESS_TIMEOUT_SECONDS)
        pytest.fail(f"Worker did not reach {expected_event!r} barrier")
    message = parent.recv()
    assert message["event"] == expected_event, message
    return process, parent


def _kill_at_barrier(
    process: multiprocessing.Process,
    control: Connection,
    database_url: str,
) -> None:
    """SIGKILL the paused worker and wait until PostgreSQL has let go of its locks."""
    process.kill()
    process.join(_PROCESS_TIMEOUT_SECONDS)
    control.close()
    assert not process.is_alive()
    assert process.exitcode is not None and process.exitcode != 0
    _wait_for_killed_backends(database_url)


def _release_at_barrier(
    process: multiprocessing.Process,
    control: Connection,
    database_url: str,
    *,
    expect_failure: bool,
) -> None:
    """Let the paused worker run on, then wait until its backend has let go."""
    control.send({"event": "release"})
    process.join(_PROCESS_TIMEOUT_SECONDS)
    control.close()
    assert not process.is_alive()
    if expect_failure:
        assert process.exitcode not in (None, 0), process.exitcode
    else:
        assert process.exitcode == 0, process.exitcode
    _wait_for_killed_backends(database_url)


def _wait_for_killed_backends(database_url: str) -> None:
    """Block until no other backend in this database is inside a transaction.

    The killed child's backend holds the ``ingestion_jobs`` row lock until it reads EOF, and
    ``FOR UPDATE SKIP LOCKED`` would skip the row in that window.
    """
    engine = create_engine(database_url, isolation_level="AUTOCOMMIT")
    open_transactions = text(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE datname = current_database()"
        " AND pid <> pg_backend_pid()"
        " AND xact_start IS NOT NULL"
    )
    deadline = time.monotonic() + _PROCESS_TIMEOUT_SECONDS
    try:
        with engine.connect() as connection:
            while True:
                remaining = connection.execute(open_transactions).scalar_one()
                if remaining == 0:
                    return
                if time.monotonic() >= deadline:
                    pytest.fail(
                        f"{remaining} backend(s) still held a transaction "
                        f"{_PROCESS_TIMEOUT_SECONDS}s after the worker was killed"
                    )
                time.sleep(0.05)
    finally:
        engine.dispose()


def _recover_expired_job(
    database_url: str,
    job_id: UUID,
    *,
    expected_exception: type[Exception] | None = None,
) -> IngestionJob:
    """Reap the killed attempt's lease, then run the production retry to its end.

    The terminal row is read back from the database rather than taken from the
    return value: a queue attempt keeps its state in memory and writes the row
    only behind the lease fence, so only the stored row proves what was published.
    """
    engine = create_engine(database_url)
    expired_at = datetime.now(timezone.utc) + timedelta(hours=1)
    try:
        with Session(engine) as db:
            reaper = IngestionWorker(
                db,
                worker_id="fault-reaper",
                now=lambda: expired_at,
            )
            assert reaper.reap_expired_leases() == 1
            reaped = db.get(IngestionJob, job_id)
            assert reaped is not None
            assert reaped.status == "pending"
            assert reaped.failure_kind == "expired_lease"
            retry = IngestionWorker(
                db,
                worker_id="fault-recovery",
                now=lambda: expired_at + timedelta(seconds=2),
            )
            if expected_exception is None:
                assert isinstance(retry.run_once(), IngestionJob)
            else:
                with pytest.raises(expected_exception):
                    retry.run_once()
            db.expire_all()
            recovered = db.get(IngestionJob, job_id)
            assert recovered is not None
            db.expunge(recovered)
            return recovered
    finally:
        engine.dispose()


def _generation_counts(db: Session, job_id: UUID) -> tuple[int, int, int]:
    return (
        len(db.scalars(select(MeasurementRaw).where(MeasurementRaw.job_id == job_id)).all()),
        len(
            db.scalars(
                select(MeasurementNormalized).where(MeasurementNormalized.job_id == job_id)
            ).all()
        ),
        len(
            db.scalars(
                select(Measurement).where(Measurement.ingestion_job_id == job_id)
            ).all()
        ),
    )


def test_process_kill_mid_write_recovers_without_partial_generation(
    guarded_database,
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "kill-mid-write.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "kill-mid-write",
    )
    process, control = _start_barrier_process(
        _run_worker_at_pipeline_barrier,
        (
            guarded_database.database_url,
            "killed-worker",
            "_step_curate",
            _LEASE_SECONDS,
        ),
        expected_event="_step_curate",
    )
    _kill_at_barrier(process, control, guarded_database.database_url)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            interrupted = db.get(IngestionJob, job_id)
            assert interrupted is not None
            assert interrupted.status == "running"
            # Progress commits beside the scientific transaction, so the killed
            # attempt's last step is visible while none of its rows are.
            assert interrupted.current_step == "curate"
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 0

        recovered = _recover_expired_job(guarded_database.database_url, job_id)
        assert recovered.status == "completed"
        assert recovered.current_step == "curate"
        assert recovered.job_attempt == 2
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get(Run, run_id).data_revision == 1
    finally:
        engine.dispose()


def _ingest_then_enqueue_reprocess(
    database_url: str,
    csv_path: Path,
    label: str,
) -> tuple[UUID, UUID, UUID, UUID]:
    """Publish one canonical generation, then queue the replacement that will crash."""
    run_id, source_id, initial_job_id = _enqueue_timeseries_job(database_url, csv_path, label)
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            initial = IngestionWorker(
                db,
                worker_id="initial-worker",
            ).run_once()
            assert isinstance(initial, IngestionJob)
            assert initial.id == initial_job_id
            replacement = enqueue_reprocess_job(
                db,
                data_source_id=str(source_id),
                actor="fault-injection-test",
                workspace_id=LEGACY_QUARANTINE_ID,
            )
            replacement_job_id = replacement.id
            db.commit()
    finally:
        engine.dispose()
    return run_id, source_id, initial_job_id, replacement_job_id


def _assert_replacement_is_canonical(
    db: Session,
    *,
    run_id: UUID,
    source_id: UUID,
    initial_job_id: UUID,
    replacement_job_id: UUID,
) -> None:
    """The replay's end state: one completed generation, the prior one superseded."""
    jobs = db.scalars(select(IngestionJob).where(IngestionJob.data_source_id == source_id)).all()
    assert [job.status for job in jobs].count("completed") == 1
    assert [job.status for job in jobs].count("superseded") == 1
    assert _generation_counts(db, initial_job_id) == (0, 0, 0)
    assert _generation_counts(db, replacement_job_id) == (
        _EXPECTED_ROW_COUNT,
        _EXPECTED_ROW_COUNT,
        _EXPECTED_ROW_COUNT,
    )
    assert db.get(Run, run_id).data_revision == 2


def test_kill_at_canonical_replacement_before_publication_converges_to_one_generation(
    guarded_database,
    tmp_path: Path,
) -> None:
    """A crash after replacement rolls back before replay and terminal publication."""
    csv_path = tmp_path / "canonical-replacement.csv"
    _write_timeseries(csv_path)
    run_id, source_id, initial_job_id, replacement_job_id = _ingest_then_enqueue_reprocess(
        guarded_database.database_url,
        csv_path,
        "canonical-replacement",
    )
    process, control = _start_barrier_process(
        _run_worker_at_pipeline_barrier,
        (
            guarded_database.database_url,
            "replacement-worker",
            "_replace_canonical_generation",
            _LEASE_SECONDS,
        ),
        expected_event="_replace_canonical_generation",
    )
    _kill_at_barrier(process, control, guarded_database.database_url)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            initial = db.get(IngestionJob, initial_job_id)
            assert initial is not None
            assert initial.status == "completed"
            replacement = db.get(IngestionJob, replacement_job_id)
            assert replacement is not None
            assert replacement.status == "running"
            assert replacement.current_step == "curate"
            assert _generation_counts(db, initial_job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert _generation_counts(db, replacement_job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 1

        recovered = _recover_expired_job(
            guarded_database.database_url,
            replacement_job_id,
        )
        assert recovered.status == "completed"
        assert recovered.job_attempt == 2
        with Session(engine) as db:
            _assert_replacement_is_canonical(
                db,
                run_id=run_id,
                source_id=source_id,
                initial_job_id=initial_job_id,
                replacement_job_id=replacement_job_id,
            )
    finally:
        engine.dispose()


def test_kill_during_empty_reprocess_leaves_the_prior_generation_canonical(
    guarded_database,
    tmp_path: Path,
) -> None:
    """An empty replacement aborts before the canonical-replacement barrier (#706)."""
    csv_path = tmp_path / "empty-reprocess.csv"
    _write_timeseries(csv_path)
    run_id, source_id, initial_job_id, replacement_job_id = _ingest_then_enqueue_reprocess(
        guarded_database.database_url,
        csv_path,
        "empty-reprocess",
    )
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            corrected = (
                db.query(Measurement)
                .join(
                    MeasurementNormalized,
                    Measurement.normalized_measurement_id == MeasurementNormalized.id,
                )
                .join(
                    MeasurementRaw,
                    MeasurementNormalized.raw_measurement_id == MeasurementRaw.id,
                )
                .filter(
                    MeasurementRaw.data_source_id == source_id,
                    MeasurementRaw.column_name == "Glucose (g/L)",
                    MeasurementRaw.row_index == 0,
                )
                .one()
            )
            corrected_measurement_id = corrected.id
            CorrectionService(
                db,
                workspace_id=LEGACY_QUARANTINE_ID,
            ).mark_invalid(
                [corrected.id],
                ctx=AuditContext(
                    actor_name="fault-injection-test",
                    source="test",
                ),
                reason="Confirmed probe fault",
            )
            db.commit()

        # The replacement file matches no metric in the catalog, so the attempt
        # normalizes nothing and stops short of the replacement barrier.
        csv_path.write_text("Time (h),Zzyzx Flux (zz)\n0,1.0\n2,2.0\n")
        process, control = _start_barrier_process(
            _run_worker_at_pipeline_barrier,
            (
                guarded_database.database_url,
                "empty-reprocess-worker",
                "_step_curate",
                _LEASE_SECONDS,
            ),
            expected_event="_step_curate",
        )
        _kill_at_barrier(process, control, guarded_database.database_url)

        with Session(engine) as db:
            assert db.get(IngestionJob, initial_job_id).status == "completed"
            assert db.get(IngestionJob, replacement_job_id).status == "running"
            assert _generation_counts(db, initial_job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get(Run, run_id).data_revision == 1

        recovered = _recover_expired_job(
            guarded_database.database_url,
            replacement_job_id,
            expected_exception=CodedIngestionInputError,
        )
        assert recovered.status == "dead_letter"
        assert recovered.failure_kind == "permanent"
        assert recovered.job_attempt == 2
        assert recovered.error_detail["code"] == "no_columns_matched_metric_catalog"
        assert recovered.error_detail["step"] == "normalize"
        assert recovered.error_detail["unresolved_columns"] == ["Zzyzx Flux (zz)"]

        with Session(engine) as db:
            initial = db.get(IngestionJob, initial_job_id)
            assert initial is not None and initial.status == "completed"
            assert _generation_counts(db, initial_job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert _generation_counts(db, replacement_job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 1
            corrected = db.get(Measurement, corrected_measurement_id)
            assert corrected is not None and corrected.quality == "bad"
    finally:
        engine.dispose()


def test_kill_after_curation_replay_preserves_corrected_canonical_and_retry_converges(
    guarded_database,
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "curation-replay.csv"
    _write_timeseries(csv_path)
    run_id, source_id, initial_job_id, replacement_job_id = _ingest_then_enqueue_reprocess(
        guarded_database.database_url,
        csv_path,
        "curation-replay",
    )
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            corrected = (
                db.query(Measurement)
                .join(
                    MeasurementNormalized,
                    Measurement.normalized_measurement_id == MeasurementNormalized.id,
                )
                .join(
                    MeasurementRaw,
                    MeasurementNormalized.raw_measurement_id == MeasurementRaw.id,
                )
                .filter(
                    MeasurementRaw.data_source_id == source_id,
                    MeasurementRaw.column_name == "Glucose (g/L)",
                    MeasurementRaw.row_index == 0,
                )
                .one()
            )
            corrected_measurement_id = corrected.id
            action = CorrectionService(
                db,
                workspace_id=LEGACY_QUARANTINE_ID,
            ).mark_invalid(
                [corrected.id],
                ctx=AuditContext(
                    actor_name="fault-injection-test",
                    source="test",
                ),
                reason="Confirmed probe fault",
            )
            action_id = str(action.id)
            db.commit()

        process, control = _start_barrier_process(
            _run_worker_at_pipeline_barrier,
            (
                guarded_database.database_url,
                "curation-replay-worker",
                "_replay_curation_actions",
                _LEASE_SECONDS,
            ),
            expected_event="_replay_curation_actions",
        )
        _kill_at_barrier(process, control, guarded_database.database_url)

        with Session(engine) as db:
            initial = db.get(IngestionJob, initial_job_id)
            replacement = db.get(IngestionJob, replacement_job_id)
            corrected = db.get(Measurement, corrected_measurement_id)
            assert initial is not None and initial.status == "completed"
            assert replacement is not None and replacement.status == "running"
            assert corrected is not None and corrected.quality == "bad"
            assert _generation_counts(db, initial_job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert _generation_counts(db, replacement_job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 1

        recovered = _recover_expired_job(
            guarded_database.database_url,
            replacement_job_id,
        )
        assert recovered.status == "completed"
        assert recovered.job_attempt == 2
        with Session(engine) as db:
            _assert_replacement_is_canonical(
                db,
                run_id=run_id,
                source_id=source_id,
                initial_job_id=initial_job_id,
                replacement_job_id=replacement_job_id,
            )
            replayed = (
                db.query(Measurement)
                .join(
                    MeasurementNormalized,
                    Measurement.normalized_measurement_id == MeasurementNormalized.id,
                )
                .join(
                    MeasurementRaw,
                    MeasurementNormalized.raw_measurement_id == MeasurementRaw.id,
                )
                .filter(
                    MeasurementRaw.data_source_id == source_id,
                    MeasurementRaw.column_name == "Glucose (g/L)",
                    MeasurementRaw.row_index == 0,
                )
                .one()
            )
            replay_events = (
                db.query(AuditLog)
                .filter(
                    AuditLog.after_json["event"].astext == "curation_replayed",
                    AuditLog.target_id == action_id,
                )
                .all()
            )
            assert replayed.id != corrected_measurement_id
            assert replayed.quality == "bad"
            assert len(replay_events) == 1
    finally:
        engine.dispose()


def test_crash_during_rollback_retries_to_a_dead_letter_with_the_intake_envelope(
    guarded_database,
    tmp_path: Path,
) -> None:
    """Attempt 1 is killed after the failure rollback; attempt 2 dead-letters permanently (#650)."""
    missing_path = tmp_path / "missing.csv"
    _, source_id, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        missing_path,
        "rollback-crash",
    )
    process, control = _start_barrier_process(
        _run_worker_at_rollback_barrier,
        (guarded_database.database_url, "rollback-worker"),
        expected_event="rollback",
    )
    _kill_at_barrier(process, control, guarded_database.database_url)
    terminal = _recover_expired_job(
        guarded_database.database_url,
        job_id,
        expected_exception=FileNotFoundError,
    )
    assert terminal.status == "dead_letter"
    assert terminal.failure_kind == "permanent"
    assert terminal.job_attempt == 2
    assert terminal.current_step == "intake"
    assert isinstance(terminal.error_detail, dict)
    assert terminal.error_detail["code"] == "source_file_missing"
    assert terminal.error_detail["step"] == "intake"
    assert terminal.error_detail["message"] == "Source file not found"
    assert terminal.error_detail["worker_failure"]["code"] == "source_file_missing"
    assert "file_path" not in terminal.error_detail
    assert str(missing_path) not in str(terminal.error_detail)
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            data_source = db.get(DataSource, source_id)
            assert data_source is not None
            uploaded_file = db.get(UploadedFile, data_source.uploaded_file_id)
            assert uploaded_file is not None
            assert uploaded_file.status == "failed"
            assert uploaded_file.upload_metadata["ingestion_error_code"] == (
                "source_file_missing"
            )
    finally:
        engine.dispose()


def test_two_workers_racing_one_job_publish_exactly_once(
    guarded_database,
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "two-workers.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "two-workers",
    )
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    workers: list[tuple[multiprocessing.Process, Connection]] = []
    for worker_id in ("racing-worker-a", "racing-worker-b"):
        parent, child = context.Pipe(duplex=False)
        process = context.Process(
            target=_race_worker,
            args=(guarded_database.database_url, worker_id, start, child),
        )
        process.start()
        child.close()
        workers.append((process, parent))

    start.set()
    messages = []
    try:
        for process, control in workers:
            assert control.poll(_PROCESS_TIMEOUT_SECONDS), "Racing worker timed out"
            messages.append(control.recv())
            process.join(_PROCESS_TIMEOUT_SECONDS)
            assert process.exitcode == 0
    finally:
        # A failed assertion on the first worker must not strand the second one
        # holding a lease and a database connection past the test.
        for process, control in workers:
            if process.is_alive():
                process.kill()
                process.join(_PROCESS_TIMEOUT_SECONDS)
            control.close()

    assert all(message["event"] == "result" for message in messages), messages
    assert sorted(message["job_id"] for message in messages if message["job_id"] is not None) == [
        str(job_id)
    ]
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            completed = db.get(IngestionJob, job_id)
            assert completed is not None
            assert completed.status == "completed"
            assert completed.job_attempt == 1
            assert completed.lease_owner is None
            assert completed.lease_token is None
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            # One revision increment is the publication count: the loser claimed
            # nothing, and a second publication of the same generation would bump it
            # again.
            assert db.get(Run, run_id).data_revision == 1
    finally:
        engine.dispose()


def test_a_stolen_lease_stops_a_real_worker_before_publication(
    guarded_database,
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "stolen-lease.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "stolen-lease",
    )
    process, control = _start_barrier_process(
        _run_worker_at_pipeline_barrier,
        (
            guarded_database.database_url,
            "stale-worker",
            "_step_curate",
            _LEASE_SECONDS,
        ),
        expected_event="_step_curate",
    )
    successor_token = uuid4()
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            db.execute(text("SET LOCAL lock_timeout = '5000ms'"))
            stolen = db.execute(
                text(
                    "UPDATE ingestion_jobs"
                    " SET lease_owner = 'successor-worker',"
                    "     lease_token = :token,"
                    "     lease_expires_at = :expires,"
                    "     heartbeat_at = :now"
                    " WHERE id = :id"
                ),
                {
                    "token": successor_token,
                    "expires": datetime.now(timezone.utc) + timedelta(minutes=5),
                    "now": datetime.now(timezone.utc),
                    "id": job_id,
                },
            ).rowcount
            db.commit()
        assert stolen == 1

        _release_at_barrier(
            process,
            control,
            guarded_database.database_url,
            expect_failure=True,
        )

        with Session(engine) as db:
            fenced = db.get(IngestionJob, job_id)
            assert fenced is not None
            assert fenced.status == "running"
            assert fenced.lease_owner == "successor-worker"
            assert fenced.lease_token == successor_token
            assert fenced.completed_at is None
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 0
    finally:
        engine.dispose()


def test_a_heartbeat_advances_while_a_real_worker_holds_a_long_write(
    guarded_database,
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "long-write.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "long-write",
    )
    process, control = _start_barrier_process(
        _run_worker_at_pipeline_barrier,
        (
            guarded_database.database_url,
            "long-write-worker",
            "_step_curate",
            _OBSERVED_LEASE_SECONDS,
        ),
        expected_event="_step_curate",
    )
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            parked = db.get(IngestionJob, job_id)
            assert parked is not None
            assert parked.current_step == "curate"
            assert _generation_counts(db, job_id) == (0, 0, 0)
            claimed_heartbeat = parked.heartbeat_at
            claimed_expiry = parked.lease_expires_at

        deadline = time.monotonic() + _PROCESS_TIMEOUT_SECONDS
        while True:
            with Session(engine) as db:
                renewed = db.get(IngestionJob, job_id)
                assert renewed is not None
                advanced = (
                    renewed.heartbeat_at > claimed_heartbeat
                    and renewed.lease_expires_at > claimed_expiry
                )
                still_staged = _generation_counts(db, job_id) == (0, 0, 0)
            assert still_staged
            if advanced:
                break
            assert time.monotonic() < deadline, (
                "a worker process holding an uncommitted scientific transaction never "
                "renewed its lease"
            )
            time.sleep(0.1)

        _release_at_barrier(
            process,
            control,
            guarded_database.database_url,
            expect_failure=False,
        )
        with Session(engine) as db:
            published = db.get(IngestionJob, job_id)
            assert published is not None
            assert published.status == "completed"
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get(Run, run_id).data_revision == 1
    finally:
        engine.dispose()


@pytest.mark.parametrize("kind,reprocess,barrier", [
    (kind, reprocess, barrier)
    for kind, barriers in (
        ("assay", ("_stage_sample_import", "_step_assay_ingest")),
        ("timeseries", ("_step_intake", "_step_parse", "_step_normalize",
                        "_step_validate", "_step_curate")),
    )
    for reprocess in (False, True)
    for barrier in (*barriers, "_complete_job", "_publish_terminal_result", "_write_attempt_state")
] + [(kind, True, "_replace_canonical_generation") for kind in ("assay", "timeseries")])
@pytest.mark.parametrize("failure", ["process", "connection"])
def test_scientific_crash_recovery_preserves_canonical_identity(
    guarded_database, tmp_path, kind, reprocess, barrier, failure
):
    database_url = guarded_database.database_url
    csv_path = tmp_path / "scientific-crash.csv"
    if kind == "assay":
        csv_path.write_text(
            "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n"
        )
    else:
        _write_timeseries(csv_path)
    result_model = AssayResult if kind == "assay" else Measurement
    result_count = 1 if kind == "assay" else _EXPECTED_ROW_COUNT
    run_id, source_id, initial_job_id = _enqueue_timeseries_job(
        database_url, csv_path, kind, kind=kind
    )
    engine = create_engine(database_url)
    prior_sample_id = None
    job_id = initial_job_id
    with Session(engine) as db:
        if reprocess:
            IngestionWorker(db).run_once()
            prior_sample_id = db.scalar(select(Sample.id).where(Sample.run_id == run_id))
            job = enqueue_reprocess_job(
                db, data_source_id=str(source_id), actor="assay-crash",
                workspace_id=LEGACY_QUARANTINE_ID,
            )
            db.commit()
            job_id = job.id
        prior_mapping_ids = set(db.scalars(select(MetricMapping.id).where(
            MetricMapping.data_source_id == source_id
        )))
    process, control = _start_barrier_process(
        _run_worker_at_pipeline_barrier,
        (database_url, "assay-crash-worker", barrier, _LEASE_SECONDS),
        expected_event=barrier,
    )
    try:
        with Session(engine) as db:
            assert db.get(Run, run_id).data_revision == int(reprocess)
            assert db.query(result_model).filter(result_model.run_id == run_id).count() == int(reprocess) * result_count
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert set(db.scalars(select(MetricMapping.id).where(
                MetricMapping.data_source_id == source_id
            ))) == prior_mapping_ids
            assert db.query(SampleImport).filter(SampleImport.ingestion_job_id == job_id).count() == 0
        if failure == "process":
            _kill_at_barrier(process, control, database_url)
        else:
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                pids = conn.execute(text(
                    "SELECT pid FROM pg_stat_activity WHERE application_name = 'assay-crash-worker' "
                    "AND datname = current_database() AND state = 'idle in transaction'"
                )).scalars().all()
                assert len(pids) == 1
                assert conn.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pids[0]}).scalar_one()
            _release_at_barrier(process, control, database_url, expect_failure=True)
        with Session(engine) as db:
            assert db.get(Run, run_id).data_revision == int(reprocess)
            assert db.query(result_model).filter(result_model.run_id == run_id).count() == int(reprocess) * result_count
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert set(db.scalars(select(MetricMapping.id).where(
                MetricMapping.data_source_id == source_id
            ))) == prior_mapping_ids
            state = db.get(IngestionJob, job_id).status
        if state == "running":
            recovered = _recover_expired_job(database_url, job_id)
        else:
            assert state == "pending"
            with Session(engine) as db:
                IngestionWorker(db, now=lambda: datetime.now(timezone.utc) + timedelta(hours=1)).run_once()
                recovered = db.get(IngestionJob, job_id)
        assert recovered.status == "completed"
        assert recovered.job_attempt == 2
        with Session(engine) as db:
            assert db.get(Run, run_id).data_revision == int(reprocess) + 1
            if reprocess:
                assert db.get(IngestionJob, initial_job_id).status == "superseded"
                assert _generation_counts(db, initial_job_id) == (0, 0, 0)
            results = db.query(result_model).filter(result_model.run_id == run_id).all()
            assert len(results) == result_count
            assert all(result.ingestion_job_id == job_id for result in results)
            if kind == "assay":
                samples = db.query(Sample).filter(Sample.run_id == run_id).all()
                assert len(samples) == 1
                if reprocess:
                    assert samples[0].id == prior_sample_id
                assert results[0].value_numeric == 4.2
                assert db.query(SampleImport).filter(SampleImport.data_source_id == source_id).count() == 1
            else:
                assert _generation_counts(db, job_id) == (result_count,) * 3
                assert sorted(result.value_numeric for result in results) == [0.1, 0.25, 13.0, 15.0]
                assert db.query(MetricMapping).filter(MetricMapping.data_source_id == source_id).count() == 2
            audit_keys = db.scalars(select(AuditLog.idempotency_key).where(
                AuditLog.idempotency_key.like(f"{job_id}:2:%")
            )).all()
            assert len(audit_keys) == len(set(audit_keys))
            assert any(key.endswith(":completed") for key in audit_keys)
            broken = db.execute(text("""
                SELECT count(*) FROM (
                    SELECT row_hash, prev_hash, lag(row_hash) OVER (ORDER BY id) prior_hash,
                        audit_log_compute_hash_v2(event_time, actor, action, target_type,
                            target_id, before_json, after_json, request_id, ip_address,
                            user_agent, workspace_id, prev_hash) expected_hash
                    FROM audit_logs
                ) chain WHERE row_hash IS DISTINCT FROM expected_hash
                    OR prev_hash IS DISTINCT FROM prior_hash
            """)).scalar_one()
            assert broken == 0
    finally:
        if process.is_alive():
            process.kill()
            process.join(_PROCESS_TIMEOUT_SECONDS)
        engine.dispose()


def _run_worker_after_scientific_commit(database_url, job_id, control):
    engine = create_engine(database_url)
    original = IngestionWorker._commit

    def pause_after_commit(worker):
        original(worker)
        if worker._db.get(IngestionJob, job_id).status == "completed":
            control.send({"event": "committed"})
            control.recv()

    IngestionWorker._commit = pause_after_commit
    try:
        with Session(engine) as db:
            IngestionWorker(db).run_once()
    finally:
        control.close()
        engine.dispose()


@pytest.mark.parametrize("kind", ["assay", "timeseries"])
@pytest.mark.parametrize("reprocess", [False, True])
def test_postcommit_kill_does_not_republish(guarded_database, tmp_path, kind, reprocess):
    database_url = guarded_database.database_url
    path = tmp_path / "committed-source.csv"
    if kind == "assay":
        path.write_text("sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4,g/L\n")
    else:
        _write_timeseries(path)
    result_model = AssayResult if kind == "assay" else Measurement
    run_id, source_id, job_id = _enqueue_timeseries_job(database_url, path, "postcommit", kind=kind)
    engine = create_engine(database_url)
    try:
        if reprocess:
            with Session(engine) as db:
                IngestionWorker(db).run_once()
                job = enqueue_reprocess_job(db, data_source_id=str(source_id), actor="postcommit",
                                            workspace_id=LEGACY_QUARANTINE_ID)
                db.commit()
                job_id = job.id
        process, control = _start_barrier_process(
            _run_worker_after_scientific_commit, (database_url, job_id), expected_event="committed"
        )
        _kill_at_barrier(process, control, database_url)
        with Session(engine) as db:
            samples = db.scalars(select(Sample.id).where(Sample.run_id == run_id)).all()
            results = db.scalars(select(result_model.id).where(result_model.run_id == run_id)).all()
            worker = IngestionWorker(db, now=lambda: datetime.now(timezone.utc) + timedelta(hours=1))
            assert worker.reap_expired_leases() == 0
            assert worker.run_once() is None
            assert db.get(IngestionJob, job_id).status == "completed"
            assert db.get(Run, run_id).data_revision == int(reprocess) + 1
            assert db.scalars(select(Sample.id).where(Sample.run_id == run_id)).all() == samples
            assert db.scalars(select(result_model.id).where(result_model.run_id == run_id)).all() == results
            assert len(samples) == (1 if kind == "assay" else 0)
            assert len(results) == (1 if kind == "assay" else _EXPECTED_ROW_COUNT)
    finally:
        engine.dispose()


def test_heartbeat_failure_stops_live_ingestion(guarded_database, tmp_path):
    csv_path = tmp_path / "heartbeat-failure.csv"
    _write_timeseries(csv_path)
    _, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url, csv_path, "heartbeat-failure"
    )
    process, control = _start_barrier_process(
        _run_worker_at_pipeline_barrier,
        (guarded_database.database_url, "heartbeat-failure", "_step_curate", 9),
        expected_event="_step_curate",
    )
    try:
        control.send("fail_heartbeat")
        process.join(_PROCESS_TIMEOUT_SECONDS)
        assert process.exitcode == WORKER_FATAL_EXIT_CODE
    finally:
        if process.is_alive():
            process.kill()
            process.join(_PROCESS_TIMEOUT_SECONDS)
        control.close()
    _wait_for_killed_backends(guarded_database.database_url)
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
        recovered = _recover_expired_job(guarded_database.database_url, job_id)
        assert recovered.status == "completed"
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (4, 4, 4)
    finally:
        engine.dispose()
