"""PostgreSQL proof of the attempt lease fence on an ingestion generation."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.state_machine import MoveRefused
from app.db.database import SessionLocal
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    AuditLog,
    DataSource,
    IngestionJob,
    Job,
    Run,
    UploadedFile,
)
from app.services.attempt_lease import LeaseLostError
from app.services.ingestion_pipeline import CodedIngestionInputError, IngestionPipeline
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND, IngestionWorker
from tests.ingestion_job_fixtures import (
    _add_timeseries_source,
    _enqueue_timeseries_job,
    _generation_counts,
    _job_row,
    _queue_row,
    _write_timeseries,
    expire_ingestion_lease,
    ingestion_job_loop,
    make_ingestion_job_due,
    steal_ingestion_lease,
)

pytestmark = pytest.mark.integration

_DEADLINE_SECONDS = 30.0
_EXPECTED_ROW_COUNT = 4
# Renewal runs at a third of this. Short enough to watch, long enough that a stall
# on the oversubscribed integration lane does not expire the lease and turn a
# passing run into a publication fence failure.
_OBSERVED_LEASE_SECONDS = 9


class _AttemptAtBarrier:
    """Runs one worker attempt in a thread and holds it inside one pipeline step.

    With ``loop_lease_seconds`` the attempt runs in the worker's job loop, whose watch
    renews the claim; otherwise nothing renews it.

    The barrier arms once, so a second attempt on the same job runs straight
    through while the first is still parked.
    """

    def __init__(
        self,
        database_url: str,
        worker_id: str,
        *,
        loop_lease_seconds: int | None = None,
        abandon_transaction: bool = False,
        fail_with: Exception | None = None,
    ):
        self._database_url = database_url
        self._worker_id = worker_id
        self._loop_lease_seconds = loop_lease_seconds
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
                if self._loop_lease_seconds is not None:
                    ingestion_job_loop(engine, lease_seconds=self._loop_lease_seconds).run_once()
                else:
                    with Session(engine) as db:
                        IngestionWorker(db, worker_id=self._worker_id).run_once()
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


def _reap(engine) -> int:
    with Session(engine) as db:
        reaped = job_queue.reap(db)
        db.commit()
    return reaped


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
        loop_lease_seconds=_OBSERVED_LEASE_SECONDS,
    )
    attempt.wrap("_step_curate", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        parked = _job_row(engine, job_id)
        assert parked.live_status == "running"
        assert parked.current_step == "curate"
        assert isinstance(parked.step_details, dict)
        assert "curate" in parked.step_details
        assert parked.started_at is not None
        claimed = _queue_row(engine, job_id)
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get_one(Run, run_id).data_revision == 0

        deadline = time.monotonic() + _DEADLINE_SECONDS
        while True:
            renewed = _queue_row(engine, job_id)
            assert renewed.lease_expires_at is not None and claimed.lease_expires_at is not None
            if renewed.lease_expires_at > claimed.lease_expires_at:
                break
            assert time.monotonic() < deadline, (
                "the heartbeat never advanced while the scientific transaction was "
                f"open: lease_expires_at {renewed.lease_expires_at}"
            )
            time.sleep(0.1)

        assert renewed.lease_token == claimed.lease_token
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)

        attempt.release()
        assert attempt.outcome == {"completed": True}, attempt.outcome
        assert _job_row(engine, job_id).status == "completed"
        published = _queue_row(engine, job_id)
        assert (published.state, published.lease_token) == ("succeeded", None)
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get_one(Run, run_id).data_revision == 1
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
    )
    attempt.wrap("_step_intake", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
        expire_ingestion_lease(guarded_database, job_id)

        assert _reap(engine) == 0
        with Session(engine) as db:
            assert IngestionWorker(db, worker_id="second-worker").run_once() is None
        assert _job_row(engine, job_id).live_status == "running"
        assert _queue_row(engine, job_id).lease_owner == "live-worker"

        _end_attempt_connections(engine, "live-worker")
        assert _reap(engine) == 1
        requeued = _job_row(engine, job_id)
        assert (requeued.status, requeued.failure_kind) == ("pending", "expired_lease")
        assert _queue_row(engine, job_id).state == "queued"

        attempt.release()
        assert "error" in attempt.outcome, attempt.outcome
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get_one(Run, run_id).data_revision == 0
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
        abandon_transaction=True,
    )
    attempt.wrap("_step_intake", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        stale_token = _queue_row(engine, job_id).lease_token
        expire_ingestion_lease(guarded_database, job_id)

        assert _reap(engine) == 1
        requeued = _job_row(engine, job_id)
        assert (requeued.status, requeued.failure_kind) == ("pending", "expired_lease")

        make_ingestion_job_due(engine, job_id)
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
            assert db.get_one(Run, run_id).data_revision == 1
        assert _job_row(engine, job_id).job_attempt == 2
        settled = _queue_row(engine, job_id)
        assert (settled.state, settled.attempt_count) == ("succeeded", 2)
        assert stale_token is not None and settled.lease_token is None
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
        fail_with=RuntimeError("simulated transient worker fault"),
    )
    attempt.wrap("_step_intake", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        expire_ingestion_lease(guarded_database, job_id)
        assert _reap(engine) == 0

        attempt.release()
        assert isinstance(attempt.outcome.get("error"), RuntimeError), attempt.outcome
        recorded = _job_row(engine, job_id)
        # The lease ran out first, so the release ends the job as the reaper would; the
        # generation keeps the attempt's own failure.
        assert (recorded.status, recorded.failure_kind) == ("pending", "expired_lease")
        assert recorded.error_detail is not None
        assert recorded.error_detail["code"] == "ingestion_worker_failed"
        assert recorded.job_attempt == 1
        queued = _queue_row(engine, job_id)
        assert (queued.state, queued.lease_token) == ("queued", None)

        assert _reap(engine) == 0
        make_ingestion_job_due(engine, job_id)
        with Session(engine) as db:
            successor = IngestionWorker(db, worker_id="successor-worker").run_once()
            assert isinstance(successor, IngestionJob)

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get_one(Run, run_id).data_revision == 1
        settled = _job_row(engine, job_id)
        assert (settled.status, settled.job_attempt) == ("completed", 2)
        assert _queue_row(engine, job_id).state == "succeeded"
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
        fail_with=CodedIngestionInputError("Missing block", code="layout_block_absent"),
    )
    attempt.wrap("_step_intake", monkeypatch)
    with SessionLocal() as db:
        attempt.start()
        try:
            expire_ingestion_lease(guarded_database, job_id)
        finally:
            attempt.release()

        source = db.get_one(DataSource, source_id)
        upload = db.get_one(UploadedFile, source.uploaded_file_id)
        assert upload.status == "failed"
        assert upload.upload_metadata["ingestion_error_code"] == "layout_block_absent"
        assert upload.upload_metadata["ingestion_error"] == (
            "The file lacks a block its layout profile declares."
        )
        assert db.get_one(IngestionJob, job_id).status == "dead_letter"
        queue_job = db.get_one(Job, job_id)
        assert (queue_job.state, queue_job.error_code) == ("failed", "layout_block_absent")
        assert queue_job.lease_token is None


def test_publication_fails_fast_when_another_session_holds_the_job_row(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The publication statement carries the control write's lock bound, not the engine's."""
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
            assert db.get_one(Run, run_id).data_revision == 0
        fenced = _job_row(engine, job_id)
        assert (fenced.live_status, fenced.completed_at) == ("running", None)
        assert _queue_row(engine, job_id).state == "running"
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
    )
    attempt.wrap("_step_curate", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    successor_token = uuid4()
    try:
        steal_ingestion_lease(guarded_database, job_id, successor_owner, successor_token)

        attempt.release()
        assert isinstance(attempt.outcome.get("error"), LeaseLostError), attempt.outcome

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get_one(Run, run_id).data_revision == 0
        fenced = _job_row(engine, job_id)
        assert (fenced.live_status, fenced.completed_at) == ("running", None)
        held = _queue_row(engine, job_id)
        assert (held.lease_owner, held.lease_token) == (successor_owner, successor_token)
    finally:
        engine.dispose()


@pytest.mark.parametrize("successor", ["claimed", "published"])
def test_a_claim_reaped_before_its_attempt_runs_publishes_nothing_under_one_worker_id(
    guarded_database,
    tmp_path: Path,
    successor: str,
) -> None:
    """Two workers started with the same explicit worker id; only the token tells them apart.

    The first stops right after its claim commits, before its attempt holds the job, so
    the reaper can take the job and the second worker can claim it again.
    """
    csv_path = tmp_path / "one-worker-id.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url,
        csv_path,
        "one-worker-id",
    )
    claimed, resume = threading.Event(), threading.Event()
    outcome: dict[str, object] = {}
    first_engine = create_engine(guarded_database.database_url)

    def first_attempt() -> None:
        try:
            with Session(first_engine) as db:
                worker = IngestionWorker(db, worker_id="restarted-worker")
                run_claim = worker.run_claim

                def paused(claim, **kwargs):
                    claimed.set()
                    resume.wait(_DEADLINE_SECONDS)
                    return run_claim(claim, **kwargs)

                worker.run_claim = paused
                outcome["result"] = worker.run_once()
        except BaseException as exc:  # noqa: BLE001 - the failure is the finding
            outcome["error"] = exc

    thread = threading.Thread(target=first_attempt, name="restarted-worker", daemon=True)
    thread.start()
    engine = create_engine(guarded_database.database_url)
    try:
        assert claimed.wait(_DEADLINE_SECONDS), "the first worker never claimed the job"
        expire_ingestion_lease(guarded_database, job_id)
        assert _reap(engine) == 1
        make_ingestion_job_due(engine, job_id)

        with Session(engine) as db:
            second = IngestionWorker(db, worker_id="restarted-worker")
            reclaim = None
            if successor == "claimed":
                reclaim = job_queue.claim(db, INGESTION_KIND, owner="restarted-worker")
                db.commit()
                assert reclaim is not None and reclaim.job_id == job_id
            else:
                completed = second.run_once()
                assert completed is not None and completed.id == job_id

            resume.set()
            thread.join(_DEADLINE_SECONDS)
            assert not thread.is_alive(), "the first attempt did not finish after resuming"
            assert isinstance(outcome.get("error"), LeaseLostError), outcome
            if reclaim is not None:
                assert _generation_counts(db, job_id) == (0, 0, 0)
                assert _job_row(engine, job_id).live_status == "running"
                second.run_claim(reclaim)

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
                _EXPECTED_ROW_COUNT,
            )
            assert db.get_one(Run, run_id).data_revision == 1
        assert _job_row(engine, job_id).status == "completed"
        settled = _queue_row(engine, job_id)
        assert (settled.state, settled.attempt_count) == ("succeeded", 2)
    finally:
        resume.set()
        thread.join(_DEADLINE_SECONDS)
        engine.dispose()
        first_engine.dispose()


def test_an_expired_lease_stops_the_attempt_at_publication(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Owner and token still match; only the expiry has passed, so the job is requeued."""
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
        loop_lease_seconds=_OBSERVED_LEASE_SECONDS,
    )
    attempt.wrap("_step_curate", monkeypatch)
    attempt.start()

    engine = create_engine(guarded_database.database_url)
    try:
        expire_ingestion_lease(guarded_database, job_id)

        attempt.release()
        assert attempt.outcome == {"completed": True}

        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)
            assert db.get_one(Run, run_id).data_revision == 0
        requeued = _job_row(engine, job_id)
        assert (requeued.status, requeued.failure_kind) == ("pending", "expired_lease")
        assert requeued.completed_at is None
        queued = _queue_row(engine, job_id)
        assert (queued.state, queued.lease_token) == ("queued", None)
    finally:
        engine.dispose()


class _PipelineThatDeadLetters(IngestionPipeline):
    """Makes a move no declaration gives a running attempt."""

    def run(self, *, job: IngestionJob, **_kwargs) -> IngestionJob:
        job.status = "dead_letter"
        return job


def test_an_undeclared_move_from_the_pipeline_fails_the_attempt_before_the_database(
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
                pipeline_cls=_PipelineThatDeadLetters,
                worker_id="undeclared-worker",
            )
            with pytest.raises(MoveRefused):
                worker.run_once()
        refused = _job_row(engine, job_id)
        assert (refused.status, refused.failure_kind) == ("pending", "transient")
        released = _queue_row(engine, job_id)
        assert (released.state, released.lease_owner) == ("queued", None)
    finally:
        engine.dispose()


def test_an_attached_inline_generation_completes_under_the_terminal_completion_rule(
    guarded_database,
    tmp_path: Path,
) -> None:
    """The corpus loader's shape: a generation with no job, in the session _complete_job reads."""
    csv_path = tmp_path / "attached.csv"
    _write_timeseries(csv_path)
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            run_id, source_id = _add_timeseries_source(db, csv_path, "attached")
            job = IngestionJob(
                id=uuid4(),
                data_source_id=source_id,
                status="pending",
                current_step="queued",
                step_details={"workspace_id": str(LEGACY_QUARANTINE_ID)},
                actor="attached-test",
            )
            db.add(job)
            db.flush()
            job_id = job.id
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
            assert db.get_one(Run, run_id).data_revision == 0
            assert db.get(Job, job_id) is None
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
            IngestionWorker(db).run_once()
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


def test_the_worker_process_names_itself_on_an_attempts_audit_rows(
    guarded_database,
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "worker-actor.csv"
    _write_timeseries(csv_path)
    _, _, job_id = _enqueue_timeseries_job(guarded_database.database_url, csv_path, "actor")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            claim = job_queue.claim(db, INGESTION_KIND, owner="worker-process")
            db.commit()
        assert claim is not None and claim.job_id == job_id

        INGESTION_KIND.body(
            claim,
            stop=threading.Event(),
            wall_deadline_monotonic=None,
            database_url=guarded_database.database_url,
        )

        assert _job_row(engine, job_id).status == "completed"
        with Session(engine) as db:
            actors = db.scalars(
                select(AuditLog.actor).where(AuditLog.request_id == f"worker:{job_id}")
            ).all()
    finally:
        engine.dispose()
    assert actors and set(actors) == {"ingestion-worker"}
