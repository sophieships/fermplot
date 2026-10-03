"""Tests for ingestion worker queue execution."""

import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import create_engine

from app.models.domain import IngestionJob
from app.services.attempt_lease import AttemptLease, LeaseLostError
from app.services.audit_context import AuditContext
from app.services.curation_errors import CurationValidationError
from app.workers import ingestion as ingestion_module
from app.workers import retry_policy as retry_policy_module
from app.workers.retry_policy import RetryPolicy
from app.workers.ingestion import (
    WORKER_FATAL_EXIT_CODE,
    IngestionQueueWakeup,
    IngestionWorker,
    enqueue_ingestion_job,
    enqueue_reprocess_job,
    listener_dsn,
)


class _FakeQuery:
    def __init__(self, jobs):
        self.jobs = jobs
        self.skip_locked = False

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def with_for_update(self, *, skip_locked=False, **kwargs):
        self.skip_locked = skip_locked
        return self

    def first(self):
        return next((job for job in self.jobs if job.status == "pending"), None)

    def all(self):
        return [job for job in self.jobs if job.status == "running"]

    def update(self, values, *, synchronize_session=False):
        updated = 0
        for job in self.jobs:
            if job.status != "running":
                continue
            for key, value in values.items():
                setattr(job, key, value)
            updated += 1
        return updated


class _FakeResult:
    def __init__(self, rowcount):
        self.rowcount = rowcount


class _FakeDB:
    """An in-memory session whose `execute` answers the lease fence.

    `fence_matches` stands in for what PostgreSQL would report; the predicate
    itself is proven in tests/test_ingestion_worker_lease.py.
    """

    def __init__(self):
        self.jobs = []
        self.query_obj = _FakeQuery(self.jobs)
        self.flushed = 0
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.fence_matches = True

    def add(self, obj):
        if isinstance(obj, IngestionJob):
            self.jobs.append(obj)

    def flush(self):
        self.flushed += 1
        for job in self.jobs:
            if job.id is None:
                job.id = uuid4()
            if job.created_at is None:
                job.created_at = datetime.now(timezone.utc)
            if job.updated_at is None:
                job.updated_at = datetime.now(timezone.utc)
            if job.available_at is None:
                job.available_at = datetime.now(timezone.utc)
            if job.max_attempts is None:
                job.max_attempts = 5
            if job.terminal_failure is None:
                job.terminal_failure = False

    def query(self, model):
        assert model is IngestionJob
        return self.query_obj

    def get(self, model, identifier):
        if model is IngestionJob:
            return next((job for job in self.jobs if job.id == identifier), None)
        return None

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True

    def expunge(self, obj):
        pass

    def execute(self, statement, params=None):
        return _FakeResult(1 if self.fence_matches else 0)


class _RecordingPipeline:
    calls = []
    fail = False

    def __init__(self, db, **kwargs):
        self.db = db

    def run(self, **kwargs):
        self.calls.append(("run", kwargs))
        if self.fail:
            raise RuntimeError("pipeline boom")
        job = kwargs["job"]
        job.actor = kwargs["actor"]
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        self.db.flush()
        return job

    def reprocess(self, **kwargs):
        self.calls.append(("reprocess", kwargs))
        if self.fail:
            raise RuntimeError("reprocess boom")
        job = kwargs["job"]
        job.actor = kwargs["actor"]
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        self.db.flush()
        return job


@pytest.fixture(autouse=True)
def _reset_pipeline():
    _RecordingPipeline.calls = []
    _RecordingPipeline.fail = False


def test_worker_claims_and_runs_queued_ingestion_job():
    db = _FakeDB()
    job = enqueue_ingestion_job(
        db,
        file_path="/tmp/source.csv",
        data_source_id=str(uuid4()),
        run_id=str(uuid4()),
        timezone_name="UTC",
        actor="upload-user",
    )

    result = IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_once(actor="worker")

    assert result is job
    assert job.status == "completed"
    assert job.job_attempt == 1
    assert db.commits == 2
    assert db.rollbacks == 0
    assert db.query_obj.skip_locked is True
    assert _RecordingPipeline.calls[0][0] == "run"
    assert _RecordingPipeline.calls[0][1]["job"] is job
    assert _RecordingPipeline.calls[0][1]["file_path"] == "/tmp/source.csv"


def test_worker_claims_and_runs_queued_reprocess_job():
    db = _FakeDB()
    job = enqueue_reprocess_job(
        db,
        data_source_id=str(uuid4()),
        actor="curator",
    )

    result = IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_once(actor="worker")

    assert result is job
    assert job.status == "completed"
    assert job.job_attempt == 1
    assert _RecordingPipeline.calls[0][0] == "reprocess"


def test_worker_loop_preserves_queued_actor():
    db = _FakeDB()
    job = enqueue_reprocess_job(
        db,
        data_source_id=str(uuid4()),
        actor="curator@example.com",
    )

    IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_once()

    assert job.actor == "curator@example.com"
    assert _RecordingPipeline.calls[0][1]["actor"] == "curator@example.com"


def test_run_job_preserves_supplied_audit_context():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    ctx = AuditContext(actor_name="curator", source="api", request_id="request-1")

    IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_job(job, ctx=ctx)

    assert _RecordingPipeline.calls[0][1]["ctx"] is ctx


def test_worker_records_structured_failure_detail():
    db = _FakeDB()
    job = enqueue_ingestion_job(
        db,
        file_path="/tmp/source.csv",
        data_source_id=str(uuid4()),
        run_id=str(uuid4()),
        timezone_name="UTC",
        actor="upload-user",
    )
    _RecordingPipeline.fail = True

    with pytest.raises(RuntimeError, match="pipeline boom"):
        IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_once(actor="worker")

    assert job.status == "pending"
    assert job.failure_kind == "transient"
    assert job.terminal_failure is False
    assert job.available_at > job.last_error_at
    assert job.job_attempt == 1
    assert job.last_error_type == "RuntimeError"
    assert job.error_detail == {
        "code": "ingestion_worker_failed",
        "step": "claimed",
        "message": "pipeline boom",
        "worker_failure": {
            "code": "ingestion_worker_failed",
            "error_type": "RuntimeError",
            "message": "pipeline boom",
            "job_id": str(job.id),
            "data_source_id": str(job.data_source_id),
            "attempt": 1,
        },
    }


class _BuggyPipeline(_RecordingPipeline):
    """Stands in for a defect in pipeline code, not a defect in the file."""

    def run(self, **kwargs):
        raise KeyError("variables")


def test_a_bug_is_retried_to_the_ceiling_then_exhausted():
    db = _FakeDB()
    job = enqueue_ingestion_job(
        db,
        file_path="/tmp/source.csv",
        data_source_id=str(uuid4()),
        run_id=str(uuid4()),
        timezone_name="UTC",
        actor="upload-user",
    )
    worker = IngestionWorker(db, pipeline_cls=_BuggyPipeline)

    for attempt in range(1, 6):
        with pytest.raises(KeyError):
            worker.run_once(actor="worker")
        assert job.job_attempt == attempt
        if attempt < 5:
            assert job.status == "pending"
            assert job.failure_kind == "transient"
            assert job.terminal_failure is False

    assert job.status == "dead_letter"
    assert job.failure_kind == "exhausted"
    assert job.terminal_failure is True
    assert job.error_detail["code"] == "ingestion_worker_failed"


def test_a_tighter_policy_ceiling_dead_letters_before_the_job_ceiling(monkeypatch):
    db = _FakeDB()
    job = enqueue_ingestion_job(
        db,
        file_path="/tmp/source.csv",
        data_source_id=str(uuid4()),
        run_id=str(uuid4()),
        timezone_name="UTC",
        actor="upload-user",
    )
    monkeypatch.setattr(
        ingestion_module,
        "FAILURE_POLICIES",
        {"ingestion_worker_failed": RetryPolicy(True, True, max_attempts=2)},
    )
    monkeypatch.setattr(
        retry_policy_module,
        "FAILURE_POLICIES",
        {"ingestion_worker_failed": RetryPolicy(True, True, max_attempts=2)},
    )
    worker = IngestionWorker(db, pipeline_cls=_BuggyPipeline)

    with pytest.raises(KeyError):
        worker.run_once(actor="worker")
    assert job.status == "pending"

    with pytest.raises(KeyError):
        worker.run_once(actor="worker")

    assert job.max_attempts == 5
    assert job.job_attempt == 2
    assert job.status == "dead_letter"
    assert job.failure_kind == "exhausted"


def test_worker_records_payload_parse_failure_detail():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    job.step_details = {"worker": {"kind": "nonsense"}}

    with pytest.raises(CurationValidationError, match="unsupported worker kind"):
        IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_job(job)

    assert job.status == "dead_letter"
    assert job.failure_kind == "permanent"
    assert job.terminal_failure is True
    assert job.job_attempt == 1
    assert job.last_error_type == "WorkerPayloadError"
    assert job.error_detail == {
        "code": "invalid_worker_payload",
        "step": "claimed",
        "message": f"Ingestion job {job.id} has unsupported worker kind 'nonsense'",
        "worker_failure": {
            "code": "invalid_worker_payload",
            "error_type": "WorkerPayloadError",
            "message": f"Ingestion job {job.id} has unsupported worker kind 'nonsense'",
            "job_id": str(job.id),
            "data_source_id": str(job.data_source_id),
            "attempt": 1,
        },
    }


def test_a_previous_attempts_code_does_not_decide_this_attempt():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    job.step_details = {"worker": {"kind": "not_a_kind"}}
    # A transient predecessor. The claim clears it, so this attempt cannot fail
    # before its first step and be auto-retried under that code's policy (#661).
    job.error_detail = {
        "code": "assay_source_read_failed",
        "step": "intake",
        "message": "The retained source file could not be read.",
    }

    with pytest.raises(CurationValidationError, match="unsupported worker kind"):
        IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_once(actor="worker")

    assert job.status == "dead_letter"
    assert job.failure_kind == "permanent"
    assert job.terminal_failure is True
    assert job.error_detail["code"] == "invalid_worker_payload"


def test_direct_job_execution_records_attempt():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")

    result = IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_job(
        job,
        actor="worker",
    )

    assert result is job
    assert job.status == "completed"
    assert job.job_attempt == 1
    assert db.commits == 0
    assert _RecordingPipeline.calls[0][0] == "reprocess"


def test_failed_job_retry_records_new_attempt():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    job.status = "failed"
    job.job_attempt = 1
    job.last_error_type = "RuntimeError"

    result = IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_job(job)

    assert result is job
    assert job.status == "completed"
    assert job.job_attempt == 2
    assert job.last_error_type is None
    assert _RecordingPipeline.calls[0][0] == "reprocess"


def test_completed_job_retry_is_idempotent():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    job.status = "completed"

    result = IngestionWorker(db, pipeline_cls=_RecordingPipeline).run_job(job)

    assert result is job
    assert _RecordingPipeline.calls == []


def test_a_lost_fence_stops_the_attempt_before_it_commits():
    db = _FakeDB()
    enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    db.fence_matches = False
    worker = IngestionWorker(db, pipeline_cls=_RecordingPipeline, worker_id="worker-a")

    committed_after_claim = None
    with pytest.raises(LeaseLostError):
        worker.claim_next()
        committed_after_claim = db.commits
        worker.run_job(
            db.jobs[0],
            commit_lifecycle=True,
            persist_failure=True,
            lease=AttemptLease(
                job_id=db.jobs[0].id,
                owner="worker-a",
                token=db.jobs[0].lease_token,
            ),
        )

    assert db.commits == committed_after_claim


def test_second_worker_cannot_claim_an_active_lease():
    db = _FakeDB()
    enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    first = IngestionWorker(db, pipeline_cls=_RecordingPipeline, worker_id="worker-a")
    second = IngestionWorker(db, pipeline_cls=_RecordingPipeline, worker_id="worker-b")

    claimed = first.claim_next()

    assert claimed is not None
    assert claimed.status == "running"
    assert claimed.lease_owner == "worker-a"
    assert second.claim_next() is None


def test_live_worker_heartbeats_through_an_independent_session():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    now = datetime(2026, 8, 29, 12, tzinfo=timezone.utc)
    worker = IngestionWorker(
        db,
        pipeline_cls=_RecordingPipeline,
        worker_id="worker-a",
        lease_seconds=30,
        heartbeat_session_factory=lambda: db,
        now=lambda: now,
    )
    worker.claim_next()
    initial_commits = db.commits

    assert worker.heartbeat(job.id, job.lease_token) is True
    assert job.heartbeat_at == now
    assert job.lease_expires_at == now + timedelta(seconds=30)
    assert db.commits == initial_commits + 1
    assert db.closed is True


def test_expired_lease_is_requeued_with_backoff():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    now = datetime(2026, 8, 29, 12, tzinfo=timezone.utc)
    job.status = "running"
    job.job_attempt = 1
    job.max_attempts = 5
    job.lease_owner = "dead-worker"
    job.lease_expires_at = now - timedelta(seconds=1)

    reaped = IngestionWorker(db, now=lambda: now).reap_expired_leases()

    assert reaped == 1
    assert job.status == "pending"
    assert job.failure_kind == "expired_lease"
    assert job.available_at == now + timedelta(seconds=1)
    assert job.lease_owner is None


def test_exhausted_lease_is_dead_lettered():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    now = datetime(2026, 8, 29, 12, tzinfo=timezone.utc)
    job.status = "running"
    job.job_attempt = job.max_attempts = 3
    job.lease_expires_at = now - timedelta(seconds=1)

    IngestionWorker(db, now=lambda: now).reap_expired_leases()

    assert job.status == "dead_letter"
    assert job.failure_kind == "exhausted"
    assert job.terminal_failure is True


def test_operator_retry_resets_the_same_generation():
    db = _FakeDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    job.status = "dead_letter"
    job.job_attempt = 5
    job.terminal_failure = True
    original_id = job.id

    retried = IngestionWorker(db).operator_retry(job.id)

    assert retried.id == original_id
    assert retried.status == "pending"
    assert retried.job_attempt == 0
    assert retried.terminal_failure is False


class _FakeListenerConnection:
    def __init__(self, *, notification=False, unlisten_error=None, wait_error=None):
        self.statements = []
        self.closed = 0
        self._notification = notification
        self._unlisten_error = unlisten_error
        self._wait_error = wait_error

    def execute(self, statement):
        rendered = statement.as_string()
        self.statements.append(rendered)
        if self._unlisten_error is not None and "UNLISTEN" in rendered:
            raise self._unlisten_error

    def notifies(self, *, timeout, stop_after):
        if self._wait_error is not None:
            raise self._wait_error
        if self._notification:
            yield object()

    def close(self):
        self.closed += 1


@pytest.mark.parametrize(
    "failure",
    [OSError("connection refused"), psycopg.OperationalError("too many connections")],
)
def test_wakeup_polls_and_backs_off_when_the_listener_cannot_connect(failure):
    attempts = []

    def refuse(dsn):
        attempts.append(dsn)
        raise failure

    wakeup = IngestionQueueWakeup(
        "postgresql://listener@localhost/fermplot",
        poll_seconds=0.01,
        connect=refuse,
    )

    assert wakeup.wait() is False
    assert wakeup.wait() is False
    assert attempts == ["postgresql://listener@localhost/fermplot"]
    wakeup.close()


def test_wakeup_backoff_is_bounded_and_resets_after_a_subscription():
    connection = _FakeListenerConnection()
    wakeup = IngestionQueueWakeup(
        "postgresql://x",
        poll_seconds=0.0,
        connect=lambda dsn: connection,
    )

    for _ in range(2000):
        wakeup._back_off()
    assert wakeup._retry_after - time.monotonic() <= 60.0

    wakeup._retry_after = 0.0
    assert wakeup.wait() is False
    assert wakeup._failures == 0
    assert connection.statements == ['LISTEN "fermplot_ingestion_jobs"']


def test_wakeup_backs_off_when_every_wait_drops_after_subscribing():
    opened = []

    def connect(dsn):
        connection = _FakeListenerConnection(
            wait_error=psycopg.OperationalError("server closed the connection")
        )
        opened.append(connection)
        return connection

    wakeup = IngestionQueueWakeup("postgresql://x", poll_seconds=0.0, connect=connect)

    for _ in range(4):
        wakeup._retry_after = 0.0
        assert wakeup.wait() is False

    assert wakeup._failures == 4
    assert len(opened) == 4
    assert all(connection.closed == 1 for connection in opened)


def test_wakeup_reports_a_notification_and_unsubscribes_on_close():
    connection = _FakeListenerConnection(notification=True)
    wakeup = IngestionQueueWakeup(
        "postgresql://x",
        poll_seconds=0.0,
        connect=lambda dsn: connection,
    )

    assert wakeup.wait() is True

    wakeup.close()
    wakeup.close()

    assert connection.statements == [
        'LISTEN "fermplot_ingestion_jobs"',
        'UNLISTEN "fermplot_ingestion_jobs"',
    ]
    assert connection.closed == 1


def test_wakeup_closes_the_connection_when_unsubscribing_fails():
    connection = _FakeListenerConnection(
        unlisten_error=psycopg.OperationalError("connection lost")
    )
    wakeup = IngestionQueueWakeup(
        "postgresql://x",
        poll_seconds=0.0,
        connect=lambda dsn: connection,
    )
    assert wakeup.wait() is False

    wakeup.close()

    assert connection.closed == 1


def test_listener_dsn_accepts_only_postgresql_binds():
    assert listener_dsn(None) is None
    assert listener_dsn(object()) is None
    assert listener_dsn(create_engine("sqlite://")) is None

    dsn = listener_dsn(create_engine("postgresql+psycopg://u:secret@h:5432/d"))

    assert dsn == "postgresql://u:secret@h:5432/d"


def test_wakeup_polls_without_a_postgresql_bind():
    assert IngestionQueueWakeup(None, poll_seconds=0.01).wait() is False


def test_worker_loop_closes_its_listener_after_a_failed_attempt(monkeypatch):
    closed = []

    class _RecordingWakeup:
        def __init__(self, dsn, *, poll_seconds):
            self.waits = 0

        def wait(self):
            self.waits += 1
            return False

        def close(self):
            closed.append(self)

    monkeypatch.setattr(ingestion_module, "IngestionQueueWakeup", _RecordingWakeup)
    monkeypatch.setattr(ingestion_module.time, "sleep", lambda seconds: None)
    db = _FakeDB()
    worker = IngestionWorker(db)
    monkeypatch.setattr(
        worker,
        "reap_expired_leases",
        lambda: (_ for _ in ()).throw(RuntimeError("reaper boom")),
    )
    stops = iter([False, True])

    worker.run_until_stopped(lambda: next(stops), poll_seconds=0.0)

    assert db.rollbacks == 1
    assert len(closed) == 1


def test_empty_claim_ends_the_control_transaction():
    db = _FakeDB()

    assert IngestionWorker(db).claim_next() is None
    assert db.rollbacks == 1
    assert IngestionWorker(db).reap_expired_leases() == 0
    assert db.rollbacks == 2


def test_worker_rollback_failure_stops_process():
    child = subprocess.run([sys.executable, "-c", """
from unittest.mock import Mock
from sqlalchemy.exc import SQLAlchemyError
from tests.test_worker import _FakeDB, _reset_pipeline
from app.workers.ingestion import IngestionWorker

_reset_pipeline.__wrapped__()
db = _FakeDB()
db.rollback = Mock(side_effect=SQLAlchemyError("rollback boom"))
worker = IngestionWorker(db)
def fail():
    print("iteration", flush=True)
    raise RuntimeError("attempt boom")
worker.reap_expired_leases = fail
stops = iter([False, False, True])
worker.run_until_stopped(lambda: next(stops), poll_seconds=0)
"""], capture_output=True, text=True, timeout=30)
    assert child.returncode == WORKER_FATAL_EXIT_CODE, child.stderr
    assert child.stdout.splitlines() == ["iteration"]
