"""Process-level fault injection against production ingestion pipeline writes."""

from __future__ import annotations

import multiprocessing
import time
from datetime import datetime, timedelta, timezone
from multiprocessing.connection import Connection
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select, text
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

# Bounds only the failure path (a worker that never reaches its barrier, a lock
# that never clears). The six-worker integration lane inside Docker Desktop's
# two-CPU VM is far slower than a lone `-n 1` run, so leave headroom.
_PROCESS_TIMEOUT_SECONDS = 60
_EXPECTED_ROW_COUNT = 4


def _run_worker_at_pipeline_barrier(
    database_url: str,
    worker_id: str,
    method_name: str,
    commit_staging: bool = False,
    control: Connection | None = None,
) -> None:
    """Run the default worker and pause after one production pipeline method.

    ``commit_staging`` commits the attempt's science transaction at the barrier.
    Production never does that mid-attempt; it is the synthetic staging commit
    the durable-staging scenario exercises.
    """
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


def _wait_for_killed_backends(database_url: str) -> None:
    """Block until no other backend in this database is inside a transaction.

    ``process.kill()`` returns once the child is reaped, but the child's
    PostgreSQL backend keeps the ``ingestion_jobs`` row lock until it reads EOF
    from the dead socket. Reaping in that window lets ``FOR UPDATE SKIP LOCKED``
    skip the row and return zero. The window is milliseconds on Linux and
    larger through Docker Desktop's port proxy, so poll instead of guessing.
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

    The reaper returns the job to the queue with a one-second backoff (attempt 1
    of the default five), so the retry worker's clock sits two seconds past the
    reaper's. ``run_once`` re-raises after persisting a failure, so a retry that
    is expected to dead-letter names its exception and the terminal row is read
    back from the database instead of the return value.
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
                recovered = retry.run_once()
                assert isinstance(recovered, IngestionJob)
            else:
                with pytest.raises(expected_exception):
                    retry.run_once()
                recovered = db.get(IngestionJob, job_id)
                assert recovered is not None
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
    _kill_at_barrier(process, control, guarded_database.database_url)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            interrupted = db.get(IngestionJob, job_id)
            assert interrupted is not None
            assert interrupted.status == "running"
            assert interrupted.current_step == "claimed"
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
    """A SIGKILL at the real replacement boundary leaves the prior generation canonical.

    The barrier sits after ``_replace_canonical_generation`` returns: the prior
    generation's deletes and its supersede UPDATE are flushed inside the
    attempt's single science transaction, and neither ``_complete_job`` nor
    ``_publish_terminal_result`` has run. That is the last write production
    reaches before publication, so this is the pre-publication crash a deploy
    can actually hit, unlike a commit injected mid-transaction.
    """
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
            False,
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
            assert replacement.current_step == "claimed"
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


def test_kill_after_synthetic_staging_commit_before_publication_converges_to_one_generation(
    guarded_database,
    tmp_path: Path,
) -> None:
    """A durable replacement staging is cleaned and published exactly once on replay.

    Production keeps one science transaction per attempt, so this barrier
    commits the staged replacement rows itself after ``_step_curate``: a
    synthetic staging commit, not a state production can reach today. It stands
    in for the staging-then-publish split the W5 worker redesign is designing.
    When a real staging commit exists, W5 must move this barrier onto it rather
    than keep exercising the synthetic one.
    """
    csv_path = tmp_path / "staging-before-publication.csv"
    _write_timeseries(csv_path)
    run_id, source_id, initial_job_id, replacement_job_id = _ingest_then_enqueue_reprocess(
        guarded_database.database_url,
        csv_path,
        "staging-before-publication",
    )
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
    _kill_at_barrier(process, control, guarded_database.database_url)

    engine = create_engine(guarded_database.database_url)
    try:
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


@pytest.mark.xfail(
    strict=True,
    reason=(
        "#650: the raising failure path rolls the pipeline's intake envelope back and "
        "persists the generic worker snapshot (code ingestion_worker_failed, step "
        "claimed) while the upload stays in processing"
    ),
)
def test_crash_during_rollback_retries_to_a_dead_letter_with_the_intake_envelope(
    guarded_database,
    tmp_path: Path,
) -> None:
    """A crash after rollback retries, and the retry's dead letter keeps the intake envelope.

    Attempt 1 is killed after the production rollback in
    ``_record_persistent_failure`` and before the failure is persisted, so the
    reaper returns the job to the queue instead of dead-lettering it. Attempt 2
    hits ``FileNotFoundError`` in ``_step_intake`` and dead-letters permanently.
    #650's Done-when bullets are asserted on that final row: the stable failure
    code, the failing step, and a failed upload status. This is the form #650's
    fix converges through (roll science back, then persist the envelope in a
    short control transaction); an attempt killed between those two writes is
    retried, never dead-lettered with a bare lease-expiry message.
    """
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
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            data_source = db.get(DataSource, source_id)
            assert data_source is not None
            uploaded_file = db.get(UploadedFile, data_source.uploaded_file_id)
            assert uploaded_file is not None
            assert uploaded_file.status == "failed"
    finally:
        engine.dispose()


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
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
    finally:
        engine.dispose()
