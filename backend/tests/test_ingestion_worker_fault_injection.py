"""Process-level fault injection against production ingestion pipeline writes."""

from __future__ import annotations

import multiprocessing
from datetime import datetime, timedelta, timezone
from multiprocessing.connection import Connection
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    Run,
    UploadedFile,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import (
    IngestionWorker,
    enqueue_ingestion_job,
    enqueue_reprocess_job,
)

pytestmark = [pytest.mark.integration, pytest.mark.fault_injection]

_PROCESS_TIMEOUT_SECONDS = 20
_EXPECTED_ROW_COUNT = 4


def _run_worker_at_pipeline_barrier(
    database_url: str,
    worker_id: str,
    method_name: str,
    commit_staging: bool = False,
    control: Connection | None = None,
) -> None:
    """Run the default worker and pause after one production pipeline method."""
    assert control is not None
    engine = create_engine(database_url)
    original = getattr(IngestionPipeline, method_name)

    def barrier(pipeline: IngestionPipeline, *args, **kwargs):
        result = original(pipeline, *args, **kwargs)
        pipeline._db.flush()
        if commit_staging:
            pipeline._db.commit()
        control.send({"event": method_name, "committed": commit_staging})
        control.recv()
        return result

    setattr(IngestionPipeline, method_name, barrier)
    try:
        with Session(engine) as db:
            IngestionWorker(
                db,
                worker_id=worker_id,
                heartbeat_session_factory=None,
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
                heartbeat_session_factory=None,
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
                heartbeat_session_factory=None,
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
    *,
    max_attempts: int = 5,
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
                    source_kind="timeseries",
                    source_name=file_path.name,
                    checksum=f"fi-{uuid4()}",
                )
            )
            db.commit()
            job = enqueue_ingestion_job(
                db,
                file_path=str(file_path),
                data_source_id=str(source_id),
                run_id=str(run_id),
                timezone_name="UTC",
                actor="fault-injection-test",
                workspace_id=LEGACY_QUARANTINE_ID,
            )
            job.max_attempts = max_attempts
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


def _kill_at_barrier(process: multiprocessing.Process, control: Connection) -> None:
    process.kill()
    process.join(_PROCESS_TIMEOUT_SECONDS)
    control.close()
    assert not process.is_alive()
    assert process.exitcode is not None and process.exitcode != 0


def _recover_expired_job(
    database_url: str,
    job_id: UUID,
    *,
    complete: bool,
) -> IngestionJob:
    engine = create_engine(database_url)
    expired_at = datetime.now(timezone.utc) + timedelta(hours=1)
    try:
        with Session(engine) as db:
            reaper = IngestionWorker(
                db,
                worker_id="fault-reaper",
                heartbeat_session_factory=None,
                now=lambda: expired_at,
            )
            assert reaper.reap_expired_leases() == 1
            reaped = db.get(IngestionJob, job_id)
            assert reaped is not None
            if not complete:
                db.expunge(reaped)
                return reaped

            assert reaped.status == "pending"
            assert reaped.failure_kind == "expired_lease"
            recovered = IngestionWorker(
                db,
                worker_id="fault-recovery",
                heartbeat_session_factory=None,
                now=lambda: expired_at + timedelta(seconds=2),
            ).run_once()
            assert isinstance(recovered, IngestionJob)
            db.refresh(recovered)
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
    """A SIGKILL after real curation flush rolls back and replays to completion."""
    csv_path = tmp_path / "kill-mid-write.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "kill-mid-write",
    )
    process, control = _start_barrier_process(
        _run_worker_at_pipeline_barrier,
        (guarded_database.database_url, "killed-worker", "_step_curate", False),
        expected_event="_step_curate",
    )
    _kill_at_barrier(process, control)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            interrupted = db.get(IngestionJob, job_id)
            assert interrupted is not None
            assert interrupted.status == "running"
            assert interrupted.current_step == "claimed"
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 0

        recovered = _recover_expired_job(
            guarded_database.database_url,
            job_id,
            complete=True,
        )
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


def test_kill_after_staging_commit_before_publication_converges_to_one_generation(
    guarded_database,
    tmp_path: Path,
) -> None:
    """Durable replacement staging is cleaned and published exactly once on replay."""
    csv_path = tmp_path / "staging-before-publication.csv"
    _write_timeseries(csv_path)
    run_id, source_id, initial_job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "staging-before-publication",
    )
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            initial = IngestionWorker(
                db,
                worker_id="initial-worker",
                heartbeat_session_factory=None,
            ).run_once()
            assert isinstance(initial, IngestionJob)
            replacement = enqueue_reprocess_job(
                db,
                data_source_id=str(source_id),
                actor="fault-injection-test",
                workspace_id=LEGACY_QUARANTINE_ID,
            )
            replacement_job_id = replacement.id
            db.commit()

        process, control = _start_barrier_process(
            _run_worker_at_pipeline_barrier,
            (
                guarded_database.database_url,
                "staging-worker",
                "_step_curate",
                True,
            ),
            expected_event="_step_curate",
        )
        _kill_at_barrier(process, control)

        with Session(engine) as db:
            assert db.get(IngestionJob, initial_job_id).status == "completed"
            assert db.get(IngestionJob, replacement_job_id).status == "running"
            assert _generation_counts(db, initial_job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert _generation_counts(db, replacement_job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get(Run, run_id).data_revision == 1

        recovered = _recover_expired_job(
            guarded_database.database_url,
            replacement_job_id,
            complete=True,
        )
        assert recovered.status == "completed"
        assert recovered.job_attempt == 2
        with Session(engine) as db:
            jobs = db.scalars(
                select(IngestionJob).where(IngestionJob.data_source_id == source_id)
            ).all()
            assert [job.status for job in jobs].count("completed") == 1
            assert [job.status for job in jobs].count("superseded") == 1
            assert _generation_counts(db, initial_job_id) == (0, 0, 0)
            assert _generation_counts(db, replacement_job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get(Run, run_id).data_revision == 2
    finally:
        engine.dispose()


@pytest.mark.xfail(
    strict=True,
    reason="#650: rollback loses the production pipeline's failure code and step",
)
def test_process_crash_during_rollback_preserves_failure_code_and_step(
    guarded_database,
    tmp_path: Path,
) -> None:
    """A crash after rollback must retain the production intake failure envelope."""
    missing_path = tmp_path / "missing.csv"
    _, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        missing_path,
        "rollback-crash",
        max_attempts=1,
    )
    process, control = _start_barrier_process(
        _run_worker_at_rollback_barrier,
        (guarded_database.database_url, "rollback-worker"),
        expected_event="rollback",
    )
    _kill_at_barrier(process, control)
    terminal = _recover_expired_job(
        guarded_database.database_url,
        job_id,
        complete=False,
    )
    assert terminal.status == "dead_letter"
    assert terminal.current_step == "intake"
    assert isinstance(terminal.error_detail, dict)
    assert terminal.error_detail["code"] == "source_file_missing"
    assert terminal.error_detail["step"] == "intake"


def test_two_workers_racing_one_job_have_single_owner(
    guarded_database,
    tmp_path: Path,
) -> None:
    """Two real workers race one job and only one publishes the generation."""
    csv_path = tmp_path / "two-workers.csv"
    _write_timeseries(csv_path)
    _, _, job_id = _enqueue_timeseries_job(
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
    for process, control in workers:
        assert control.poll(_PROCESS_TIMEOUT_SECONDS), "Racing worker timed out"
        messages.append(control.recv())
        process.join(_PROCESS_TIMEOUT_SECONDS)
        control.close()
        assert process.exitcode == 0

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
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
    finally:
        engine.dispose()
