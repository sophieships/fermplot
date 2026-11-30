"""PostgreSQL proof of the attempt lease fence and the ingestion lifecycle rules."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.core.state_machine import MoveRefused
from app.db.database import SessionLocal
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
from app.services.attempt_lease import LeaseLostError
from app.services.ingestion_pipeline import CodedIngestionInputError, IngestionPipeline
from app.workers.ingestion import IngestionWorker, enqueue_ingestion_job
from tests.upload_fixtures import backdate_ingestion_job

pytestmark = pytest.mark.integration

_DEADLINE_SECONDS = 30.0
_EXPECTED_ROW_COUNT = 4
# Renewal runs at a third of this. Short enough to watch, long enough that a stall
# on the oversubscribed integration lane does not expire the lease and turn a
# passing run into a publication fence failure.
_OBSERVED_LEASE_SECONDS = 9
# Renewal at a third of this never fires inside a case, so a lease these tests
# expire by hand stays expired.
_UNRENEWED_LEASE_SECONDS = 600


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
            file_path=str(file_path),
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
                file_path=str(file_path),
                data_source_id=str(source_id),
                run_id=str(run_id),
                timezone_name="UTC",
                actor="lease-test",
                workspace_id=LEGACY_QUARANTINE_ID,
            )
            db.commit()
            return run_id, source_id, job.id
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
        len(db.scalars(select(Measurement).where(Measurement.ingestion_job_id == job_id)).all()),
    )


class _AttemptAtBarrier:
    """Runs one worker attempt in a thread and holds it inside one pipeline step.

    The barrier arms once, so a second attempt on the same job runs straight
    through while the first is still parked.
    """

    def __init__(
        self,
        database_url: str,
        worker_id: str,
        *,
        lease_seconds: int = 60,
        abandon_transaction: bool = False,
        fail_with: Exception | None = None,
    ):
        self._database_url = database_url
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._abandon_transaction = abandon_transaction
        self._fail_with = fail_with
        self.reached = threading.Event()
        self.timed_out = threading.Event()
        self._release = threading.Event()
        self._arm = threading.Lock()
        self._armed = True
        self._thread: threading.Thread | None = None
        self.outcome: dict[str, object] = {}

    def wrap(self, step_name: str, monkeypatch: pytest.MonkeyPatch) -> None:
        original = getattr(IngestionPipeline, step_name)

        def barrier(pipeline: IngestionPipeline, *args, **kwargs):
            result = original(pipeline, *args, **kwargs)
            with self._arm:
                hold, self._armed = self._armed, False
            if hold:
                if self._abandon_transaction:
                    # Stands in for the attempt's process dying. Reassignment is
                    # unreachable while the attempt's transaction is open, because
                    # it key-shares the job row the reaper needs FOR UPDATE.
                    pipeline._db.rollback()  # noqa: SLF001 - no public equivalent
                self.reached.set()
                if not self._release.wait(_DEADLINE_SECONDS):
                    # A flag, not an assert: the attempt thread records every
                    # exception, so an AssertionError raised here would reach the
                    # test as the LeaseLostError it is looking for. release()
                    # fails the test on this flag from the main thread instead.
                    self.timed_out.set()
                if self._fail_with is not None:
                    raise self._fail_with
            return result

        monkeypatch.setattr(IngestionPipeline, step_name, barrier)

    def start(self) -> None:
        # A per-attempt application_name is how a test ends this attempt's
        # connections without touching another case's.
        engine = create_engine(
            self._database_url,
            connect_args={"application_name": self._worker_id},
        )

        def attempt() -> None:
            try:
                with Session(engine) as db:
                    IngestionWorker(
                        db,
                        worker_id=self._worker_id,
                        lease_seconds=self._lease_seconds,
                    ).run_once()
                self.outcome["completed"] = True
            except BaseException as exc:  # noqa: BLE001 - the failure is the finding
                self.outcome["error"] = exc
            finally:
                engine.dispose()

        self._thread = threading.Thread(target=attempt, name=self._worker_id, daemon=True)
        self._thread.start()
        if not self.reached.wait(_DEADLINE_SECONDS):
            # Release it before failing: a thread parked on the barrier holds the
            # monkeypatched class method and a database session past teardown.
            self._release.set()
            self._thread.join(timeout=_DEADLINE_SECONDS)
            raise AssertionError("attempt never reached its barrier")

    def release(self) -> None:
        assert self._thread is not None
        self._release.set()
        self._thread.join(timeout=_DEADLINE_SECONDS)
        assert not self._thread.is_alive(), "attempt did not finish after release"
        assert not self.timed_out.is_set(), (
            "the barrier deadline expired, so the attempt's outcome is a timeout "
            "rather than a fence result"
        )


def _end_attempt_connections(engine, application_name: str) -> None:
    """Wait for every backend held by an attempt to terminate."""
    with Session(engine) as db:
        # Without a timeout PostgreSQL only confirms the signal, leaving locks
        # held until the backend exits and racing the reaper assertion (#796).
        results = db.execute(
            text(
                "SELECT pid, pg_terminate_backend(pid, :timeout_ms) FROM pg_stat_activity"
                " WHERE application_name = :name AND pid <> pg_backend_pid()"
            ),
            {"name": application_name, "timeout_ms": int(_DEADLINE_SECONDS * 1000)},
        ).all()
        db.commit()
    assert results, f"no backends found for attempt {application_name}"
    for pid, terminated in results:
        assert terminated, f"attempt backend {pid} did not terminate within the deadline"


def _job_row(engine, job_id: UUID) -> IngestionJob:
    with Session(engine) as db:
        job = db.get(IngestionJob, job_id)
        assert job is not None
        db.expunge(job)
        return job


def test_progress_and_heartbeat_commit_while_the_science_transaction_is_open(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_path = tmp_path / "observed.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "observed",
    )
    attempt = _AttemptAtBarrier(
        guarded_database.database_url,
        "observed-worker",
        lease_seconds=_OBSERVED_LEASE_SECONDS,
    )
    attempt.wrap("_step_curate", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        parked = _job_row(engine, job_id)
        assert parked.status == "running"
        assert parked.current_step == "curate"
        assert isinstance(parked.step_details, dict)
        assert "curate" in parked.step_details
        assert parked.started_at is not None
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 0

        deadline = time.monotonic() + _DEADLINE_SECONDS
        while True:
            renewed = _job_row(engine, job_id)
            if (
                renewed.heartbeat_at > parked.heartbeat_at
                and renewed.lease_expires_at > parked.lease_expires_at
            ):
                break
            assert time.monotonic() < deadline, (
                "the heartbeat never advanced while the scientific transaction was "
                f"open: heartbeat_at {renewed.heartbeat_at}, "
                f"lease_expires_at {renewed.lease_expires_at}"
            )
            time.sleep(0.1)

        assert renewed.lease_token == parked.lease_token
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)

        attempt.release()
        assert attempt.outcome == {"completed": True}, attempt.outcome
        published = _job_row(engine, job_id)
        assert published.status == "completed"
        assert published.lease_owner is None
        assert published.lease_token is None
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get(Run, run_id).data_revision == 1
    finally:
        engine.dispose()


def test_a_live_attempt_is_not_reaped_before_its_first_measurement_row(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bound on reassignment is the attempt's transaction, not its lease."""
    csv_path = tmp_path / "live-intake.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "live-intake",
    )
    attempt = _AttemptAtBarrier(
        guarded_database.database_url,
        "live-worker",
        lease_seconds=_UNRENEWED_LEASE_SECONDS,
    )
    attempt.wrap("_step_intake", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
        backdate_ingestion_job(engine, job_id, "lease_expires_at")

        with Session(engine) as db:
            assert IngestionWorker(db, worker_id="lease-reaper").reap_expired_leases() == 0
        with Session(engine) as db:
            assert IngestionWorker(db, worker_id="second-worker").run_once() is None
        held = _job_row(engine, job_id)
        assert held.status == "running"
        assert held.lease_owner == "live-worker"

        _end_attempt_connections(engine, "live-worker")
        with Session(engine) as db:
            assert IngestionWorker(db, worker_id="lease-reaper").reap_expired_leases() == 1
        requeued = _job_row(engine, job_id)
        assert requeued.status == "pending"
        assert requeued.failure_kind == "expired_lease"
        assert requeued.lease_owner is None

        attempt.release()
        assert "error" in attempt.outcome, attempt.outcome
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 0
    finally:
        engine.dispose()


def test_a_reaped_attempt_publishes_nothing_after_its_replacement_completes(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stale attempt's failure path opens a new transaction and still fences."""
    csv_path = tmp_path / "reaped-early.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "reaped-early",
    )
    attempt = _AttemptAtBarrier(
        guarded_database.database_url,
        "stale-worker",
        lease_seconds=_UNRENEWED_LEASE_SECONDS,
        abandon_transaction=True,
    )
    attempt.wrap("_step_intake", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        stale_token = _job_row(engine, job_id).lease_token
        backdate_ingestion_job(engine, job_id, "lease_expires_at")

        with Session(engine) as db:
            assert IngestionWorker(db, worker_id="lease-reaper").reap_expired_leases() == 1
        requeued = _job_row(engine, job_id)
        assert requeued.status == "pending"
        assert requeued.failure_kind == "expired_lease"
        assert requeued.lease_owner is None

        backdate_ingestion_job(engine, job_id, "available_at")
        with Session(engine) as db:
            replacement = IngestionWorker(db, worker_id="replacement-worker").run_once()
            assert isinstance(replacement, IngestionJob)
        assert _job_row(engine, job_id).status == "completed"

        attempt.release()
        assert isinstance(attempt.outcome.get("error"), LeaseLostError), attempt.outcome

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get(Run, run_id).data_revision == 1
        settled = _job_row(engine, job_id)
        assert settled.status == "completed"
        assert settled.job_attempt == 2
        assert settled.lease_token != stale_token
        assert settled.lease_owner is None
    finally:
        engine.dispose()


def test_a_stale_attempt_records_its_failure_before_the_successor_publishes(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An expired lease nobody has reclaimed is still the attempt's to close out."""
    csv_path = tmp_path / "failure-first.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "failure-first",
    )
    attempt = _AttemptAtBarrier(
        guarded_database.database_url,
        "failing-worker",
        lease_seconds=_UNRENEWED_LEASE_SECONDS,
        fail_with=RuntimeError("simulated transient worker fault"),
    )
    attempt.wrap("_step_intake", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        backdate_ingestion_job(engine, job_id, "lease_expires_at")
        with Session(engine) as db:
            assert IngestionWorker(db, worker_id="lease-reaper").reap_expired_leases() == 0

        attempt.release()
        assert isinstance(attempt.outcome.get("error"), RuntimeError), attempt.outcome
        recorded = _job_row(engine, job_id)
        assert recorded.status == "pending"
        assert recorded.failure_kind == "transient"
        assert recorded.job_attempt == 1
        assert recorded.lease_owner is None
        assert recorded.lease_token is None

        with Session(engine) as db:
            assert IngestionWorker(db, worker_id="lease-reaper").reap_expired_leases() == 0
        backdate_ingestion_job(engine, job_id, "available_at")
        with Session(engine) as db:
            successor = IngestionWorker(db, worker_id="successor-worker").run_once()
            assert isinstance(successor, IngestionJob)

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get(Run, run_id).data_revision == 1
        settled = _job_row(engine, job_id)
        assert settled.status == "completed"
        assert settled.job_attempt == 2
        assert settled.lease_owner is None
    finally:
        engine.dispose()


def test_an_attempt_with_an_expired_lease_can_record_a_terminal_upload_failure(
    guarded_database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    csv_path = tmp_path / "expired-failure.csv"
    _write_timeseries(csv_path)
    database_url = guarded_database.database_url
    _, source_id, job_id = _enqueue_timeseries_job(database_url, csv_path, "expired-failure")
    attempt = _AttemptAtBarrier(
        database_url,
        "failing-worker",
        lease_seconds=_UNRENEWED_LEASE_SECONDS,
        fail_with=CodedIngestionInputError("Missing block", code="layout_block_absent"),
    )
    attempt.wrap("_step_intake", monkeypatch)
    with SessionLocal() as db:
        attempt.start()
        try:
            backdate_ingestion_job(db.get_bind(), job_id, "lease_expires_at")
        finally:
            attempt.release()

        source = db.get(DataSource, source_id)
        upload = db.get(UploadedFile, source.uploaded_file_id)
        assert upload.status == "failed"
        assert upload.upload_metadata["ingestion_error_code"] == "layout_block_absent"
        assert upload.upload_metadata["ingestion_error"] == (
            "The file lacks a block its layout profile declares."
        )
        job = db.get(IngestionJob, job_id)
        assert job.status == "dead_letter"
        assert job.lease_owner is None
        assert job.lease_token is None
        assert job.lease_expires_at is None
        assert job.heartbeat_at is None


def test_publication_fails_fast_when_another_session_holds_the_job_row(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The publication statement carries the lease write's lock bound, not the engine's."""
    csv_path = tmp_path / "held-row.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "held-row",
    )
    attempt = _AttemptAtBarrier(guarded_database.database_url, "blocked-worker")
    attempt.wrap("_step_curate", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as holder:
            # FOR NO KEY UPDATE takes the row without waiting on the attempt's own
            # FOR KEY SHARE, and refuses the attempt's publication UPDATE.
            holder.execute(
                text("SELECT 1 FROM ingestion_jobs WHERE id = :id FOR NO KEY UPDATE"),
                {"id": job_id},
            )
            attempt.release()
            error = attempt.outcome.get("error")
            assert isinstance(error, DBAPIError), attempt.outcome
            assert error.orig.sqlstate == "55P03"
            holder.rollback()

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 0
        fenced = _job_row(engine, job_id)
        assert fenced.status == "running"
        assert fenced.completed_at is None
    finally:
        engine.dispose()


@pytest.mark.parametrize("successor_owner", ["successor-worker", "stale-worker"])
def test_a_stolen_lease_stops_the_stale_attempt_at_publication(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    successor_owner: str,
) -> None:
    """Reassignment after the stale attempt's last progress write.

    The second parameter reuses the stale attempt's own ``lease_owner``, which is
    what a worker restarted under its old identity produces: only the token tells
    the attempts apart, so it is the token half of the fence under test.
    """
    csv_path = tmp_path / "stolen-late.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "stolen-late",
    )
    attempt = _AttemptAtBarrier(
        guarded_database.database_url,
        "stale-worker",
        lease_seconds=_UNRENEWED_LEASE_SECONDS,
    )
    attempt.wrap("_step_curate", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    successor_token = uuid4()
    try:
        backdate_ingestion_job(engine, job_id, "lease_expires_at")

        # The reaper takes FOR UPDATE, which the attempt's own FOR KEY SHARE on this
        # row refuses, so a live attempt's job cannot be reaped out from under it.
        # Only the non-key UPDATE every fenced write uses reaches the row.
        with Session(engine) as db:
            assert IngestionWorker(db, worker_id="lease-reaper").reap_expired_leases() == 0

        with Session(engine) as db:
            db.execute(text("SET LOCAL lock_timeout = '2000ms'"))
            stolen = db.execute(
                text(
                    "UPDATE ingestion_jobs"
                    " SET lease_owner = :owner,"
                    "     lease_token = :token,"
                    "     lease_expires_at = :expires,"
                    "     heartbeat_at = :now"
                    " WHERE id = :id"
                ),
                {
                    "owner": successor_owner,
                    "token": successor_token,
                    "expires": datetime.now(timezone.utc) + timedelta(minutes=5),
                    "now": datetime.now(timezone.utc),
                    "id": job_id,
                },
            ).rowcount
            db.commit()
        assert stolen == 1

        attempt.release()
        assert isinstance(attempt.outcome.get("error"), LeaseLostError), attempt.outcome

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 0
        fenced = _job_row(engine, job_id)
        assert fenced.status == "running"
        assert fenced.lease_owner == successor_owner
        assert fenced.lease_token == successor_token
        assert fenced.completed_at is None
    finally:
        engine.dispose()


def test_an_expired_lease_stops_the_attempt_at_publication(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Owner and token still match; only the expiry has passed."""
    csv_path = tmp_path / "expired-lease.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "expired-lease",
    )
    attempt = _AttemptAtBarrier(
        guarded_database.database_url,
        "expiring-worker",
        lease_seconds=_UNRENEWED_LEASE_SECONDS,
    )
    attempt.wrap("_step_curate", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        held = _job_row(engine, job_id)
        backdate_ingestion_job(engine, job_id, "lease_expires_at")

        attempt.release()
        assert isinstance(attempt.outcome.get("error"), LeaseLostError), attempt.outcome

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get(Run, run_id).data_revision == 0
        fenced = _job_row(engine, job_id)
        assert fenced.status == "running"
        assert fenced.lease_owner == held.lease_owner
        assert fenced.lease_token == held.lease_token
        assert fenced.completed_at is None
    finally:
        engine.dispose()


class _PipelineThatRequeues(IngestionPipeline):
    """Makes the worker's own move, which the declaration gives the worker alone."""

    def run(self, *, job: IngestionJob, **_kwargs) -> IngestionJob:
        job.status = "pending"
        return job


def test_an_undeclared_move_from_the_worker_is_refused_before_the_database(
    guarded_database,
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "undeclared.csv"
    _write_timeseries(csv_path)
    _, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "undeclared",
    )
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            worker = IngestionWorker(
                db,
                pipeline_cls=_PipelineThatRequeues,
                worker_id="undeclared-worker",
                lease_seconds=_UNRENEWED_LEASE_SECONDS,
            )
            with pytest.raises(MoveRefused):
                worker.run_once()
            db.rollback()
        held = _job_row(engine, job_id)
        assert (held.status, held.lease_owner) == ("running", "undeclared-worker")
    finally:
        engine.dispose()


def test_an_attached_attempt_completes_under_the_terminal_completion_rule(
    guarded_database,
    tmp_path: Path,
) -> None:
    """The corpus loader's shape: the job row is in the session _complete_job queries."""
    csv_path = tmp_path / "attached.csv"
    _write_timeseries(csv_path)
    run_id, source_id, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "attached",
    )
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            job = db.get(IngestionJob, job_id)
            # _complete_job's own reads autoflush the attached job, so a terminal
            # status written before the completion time reaches
            # chk_ingestion_jobs_terminal_completed_at as an incomplete row.
            completed = IngestionPipeline(db).run(
                file_path=str(csv_path),
                data_source_id=str(source_id),
                run_id=str(run_id),
                timezone="UTC",
                actor="attached-test",
                job=job,
                workspace_id=LEGACY_QUARANTINE_ID,
            )
            db.commit()
            assert completed.status == "completed"
        persisted = _job_row(engine, job_id)
        assert persisted.status == "completed"
        assert persisted.completed_at is not None
        with Session(engine) as db:
            assert db.get(Run, run_id).data_revision == 0
    finally:
        engine.dispose()


def test_a_claimed_and_an_inline_attempt_record_the_release_that_ran_them(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued_path, inline_path = tmp_path / "queued.csv", tmp_path / "inline.csv"
    _write_timeseries(queued_path)
    _write_timeseries(inline_path)
    monkeypatch.delenv("IMAGE_TAG", raising=False)
    _, _, job_id = _enqueue_timeseries_job(guarded_database.database_url, queued_path, "queued")
    engine = create_engine(guarded_database.database_url)
    try:
        assert _job_row(engine, job_id).release is None
        monkeypatch.setenv("IMAGE_TAG", "sha-worker")
        with Session(engine) as db:
            IngestionWorker(db, lease_seconds=_UNRENEWED_LEASE_SECONDS).run_once()
        claimed = _job_row(engine, job_id)
        assert (claimed.status, claimed.release) == ("completed", "sha-worker")

        def run_inline(label: str) -> IngestionJob:
            with Session(engine) as db:
                run_id, source_id = _add_timeseries_source(db, inline_path, label)
                job_id = (
                    IngestionPipeline(db)
                    .run(
                        file_path=str(inline_path),
                        data_source_id=str(source_id),
                        run_id=str(run_id),
                        timezone="UTC",
                        actor="release-test",
                        workspace_id=LEGACY_QUARANTINE_ID,
                    )
                    .id
                )
                db.commit()
            return _job_row(engine, job_id)

        assert run_inline("tagged").release == "sha-worker"
        monkeypatch.delenv("IMAGE_TAG")
        assert run_inline("untagged").release is None
    finally:
        engine.dispose()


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
    INSERT INTO ingestion_jobs (
        id, data_source_id, status, completed_at,
        lease_owner, lease_token, lease_expires_at, heartbeat_at
    )
    VALUES (
        :id, :data_source_id, :status, :completed_at,
        :lease_owner, :lease_token, :lease_expires_at, :heartbeat_at
    )
    """
)


def _job_values(source_id: UUID, **overrides) -> dict[str, object]:
    values: dict[str, object] = {
        "id": uuid4(),
        "data_source_id": source_id,
        "status": "pending",
        "completed_at": None,
        "lease_owner": None,
        "lease_token": None,
        "lease_expires_at": None,
        "heartbeat_at": None,
    }
    values.update(overrides)
    return values


_HALF_A_LEASE = {
    "lease_owner": "half-a-lease",
    "lease_token": uuid4(),
    "lease_expires_at": datetime(2026, 9, 4, tzinfo=timezone.utc),
    "heartbeat_at": datetime(2026, 9, 4, tzinfo=timezone.utc),
}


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
    ]
    # One field at a time, so no one conjunct of the lease-fields rule can be
    # dropped without a failing test.
    + [
        (
            {"status": "running", field: value},
            "chk_ingestion_jobs_lease_fields_together",
        )
        for field, value in _HALF_A_LEASE.items()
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
            assert exc_info.value.orig.sqlstate == "23514"
            assert constraint in str(exc_info.value.orig)
    finally:
        engine.dispose()


def test_a_terminal_job_cannot_commit_while_it_still_holds_a_lease(
    guarded_database,
) -> None:
    engine = create_engine(guarded_database.migration_database_url)
    try:
        source_id = _seed_source(engine)
        now = datetime.now(timezone.utc)
        leased = _job_values(
            source_id,
            status="running",
            lease_owner="abandoning-worker",
            lease_token=uuid4(),
            lease_expires_at=now + timedelta(minutes=5),
            heartbeat_at=now,
        )
        with engine.connect() as conn:
            conn.execute(_INSERT_JOB, leased)
            conn.commit()
            conn.execute(
                text(
                    "UPDATE ingestion_jobs SET status = 'completed', completed_at = :now"
                    " WHERE id = :id"
                ),
                {"now": now, "id": leased["id"]},
            )
            with pytest.raises(DBAPIError) as exc_info:
                conn.commit()
            assert exc_info.value.orig.sqlstate == "23514"
            assert "still holds a lease" in str(exc_info.value.orig)
    finally:
        engine.dispose()


def test_a_terminal_job_may_release_its_lease_in_a_later_statement(
    guarded_database,
) -> None:
    """The rule is deferred because the worker clears the lease after the status."""
    engine = create_engine(guarded_database.migration_database_url)
    try:
        source_id = _seed_source(engine)
        now = datetime.now(timezone.utc)
        leased = _job_values(
            source_id,
            status="running",
            lease_owner="finishing-worker",
            lease_token=uuid4(),
            lease_expires_at=now + timedelta(minutes=5),
            heartbeat_at=now,
        )
        with engine.connect() as conn:
            conn.execute(_INSERT_JOB, leased)
            conn.commit()
            conn.execute(
                text(
                    "UPDATE ingestion_jobs SET status = 'completed', completed_at = :now"
                    " WHERE id = :id"
                ),
                {"now": now, "id": leased["id"]},
            )
            conn.execute(
                text(
                    "UPDATE ingestion_jobs SET lease_owner = NULL, lease_token = NULL,"
                    " lease_expires_at = NULL, heartbeat_at = NULL WHERE id = :id"
                ),
                {"id": leased["id"]},
            )
            conn.commit()
            assert (
                conn.execute(
                    text("SELECT status FROM ingestion_jobs WHERE id = :id"),
                    {"id": leased["id"]},
                ).scalar_one()
                == "completed"
            )
    finally:
        engine.dispose()


def test_an_unleased_running_job_is_a_legal_state(guarded_database) -> None:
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
                    text("SELECT lease_expires_at FROM ingestion_jobs WHERE id = :id"),
                    {"id": inline["id"]},
                ).scalar_one()
                is None
            )
    finally:
        engine.dispose()
