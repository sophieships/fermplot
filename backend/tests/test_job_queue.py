"""The jobs table through its service and queue: receipt, order, slots, lease fence, reaping."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import Request
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.core.attempt_policies import FamilyPolicy
from app.models.domain import Job, Workspace
from app.schemas.experiments import ExperimentCreate
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.experiments import create_experiment
from app.services.jobs import (
    JobAlreadyLive,
    NewJob,
    enqueue,
    enqueue_many,
    request_cancel,
    visible_job,
)
from app.workers import job_backends, job_kinds, job_queue
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_queue import JobRefused
from tests.planning_fixtures import planning as planning
from tests.response_fixtures import started_thread, wait_until

pytestmark = [pytest.mark.core, pytest.mark.integration]

_REQUEST = Request({"type": "http", "headers": [], "client": None})
_POLICY = FamilyPolicy(
    max_attempts=2,
    lease_seconds=60,
    heartbeat_seconds=20,
    sql_deadline_seconds=30,
    wall_deadline_seconds=120,
)
_CLAIM_STAMPS = ("claimed_at", "lease_expires_at", "sql_deadline_at", "wall_deadline_at")


@pytest.fixture
def queue(planning, monkeypatch):
    """Register one probe kind and return the engine, the actor and that kind."""
    _, engine, actor = planning
    monkeypatch.setattr(job_kinds, "_KINDS", {})
    kind = register_kind(
        JobKind(
            name="probe",
            body=lambda *_args, **_kwargs: None,
            policy=_POLICY,
            retryable=frozenset({"flaky"}),
            slots_per_workspace=1,
        )
    )
    return engine, actor, kind


def _workspace(engine):
    with Session(engine) as db:
        workspace = Workspace(id=uuid4(), slug=f"jobs-{uuid4().hex[:8]}", name="Jobs")
        db.add(workspace)
        db.commit()
        return workspace.id


def _enqueue(engine, actor, *jobs, workspace_id=None, kind="probe"):
    """Stage and commit jobs outside a command, so they carry no receipt."""
    context = CommandContext(
        receipt_id=None,
        workspace_id=workspace_id or actor.active_workspace.id,
        actor=actor,
        audit=None,
        request=None,
    )
    new = jobs or (NewJob(kind=kind, max_attempts=_POLICY.max_attempts),)
    with Session(engine) as db:
        ids = enqueue_many(db, context, new)
        db.commit()
    return ids if jobs else ids[0]


def _call(engine, function, *args, **kwargs):
    with Session(engine) as db:
        result = function(db, *args, **kwargs)
        db.commit()
    return result


def _claim(engine, kind):
    return _call(engine, job_queue.claim, kind, owner="test-worker")


def _stored(engine, job_id):
    with Session(engine) as db:
        job = db.get(Job, job_id)
        db.expunge(job)
    return job


def _cancel(engine, actor, job_id):
    with Session(engine) as db:
        request_cancel(db, visible_job(db, actor.active_workspace.id, job_id, lock=True))
        db.commit()
    return _stored(engine, job_id)


def _lapse(backdate_row, job_id, seconds):
    backdate_row("jobs", job_id, timedelta(seconds=seconds), *_CLAIM_STAMPS)


def _command(db, actor, key, *, fail):
    def handler(context):
        result = create_experiment(db, context)
        enqueue(db, context, NewJob(kind="probe", max_attempts=1, payload={"key": key}))
        if fail:
            raise RuntimeError("the command fails after it staged its job")
        return result

    return run_scoped_command(
        _REQUEST,
        db,
        actor,
        CommandRequest(
            operation="experiment.create",
            idempotency_key=key,
            path={},
            body=ExperimentCreate(name=key, experiment_type="optimization").model_dump(mode="json"),
        ),
        handler=handler,
        check_visibility=lambda: None,
        minimum_role="scientist",
        capability="planning",
    )


def test_a_job_exists_exactly_when_its_commands_receipt_does(queue):
    engine, actor, _ = queue

    with Session(engine) as db, pytest.raises(RuntimeError):
        _command(db, actor, "job-rolled-back", fail=True)
    with Session(engine) as db:
        receipt_id = _command(db, actor, "job-committed", fail=False).receipt.id

    with Session(engine) as db:
        jobs = db.query(Job).all()
        keys = set(db.scalars(text("SELECT idempotency_key FROM command_receipts")))
    assert [(job.receipt_id, job.payload, job.state) for job in jobs] == [
        (receipt_id, {"key": "job-committed"}, "queued")
    ]
    assert "job-rolled-back" not in keys

    with Session(engine) as db:
        db.execute(text("DELETE FROM experiments"))
        db.commit()
        assert db.query(Job).count() == 0


def test_claims_take_each_workspaces_oldest_job_and_pass_over_a_full_workspace(queue):
    engine, actor, kind = queue
    other = _workspace(engine)
    first = _enqueue(engine, actor)
    second = _enqueue(engine, actor)
    elsewhere = _enqueue(engine, actor, workspace_id=other)

    claimed = _claim(engine, kind)
    passed_over = _claim(engine, kind)

    assert (claimed.job_id, claimed.attempt) == (first, 1)
    assert passed_over.job_id == elsewhere
    assert _claim(engine, kind) is None
    assert _call(engine, job_queue.finish, claimed, "succeeded") == "succeeded"
    assert _claim(engine, kind).job_id == second


def test_a_job_is_not_claimed_before_its_run_after(queue, backdate_row):
    engine, actor, kind = queue
    with Session(engine) as db:
        later = db.scalar(text("SELECT clock_timestamp() + interval '1 hour'"))
    (waiting,) = _enqueue(engine, actor, NewJob(kind="probe", max_attempts=1, run_after=later))

    assert _claim(engine, kind) is None
    backdate_row("jobs", waiting, timedelta(hours=2), "run_after")
    assert _claim(engine, kind).job_id == waiting


def test_a_superseded_claim_is_refused_and_writes_nothing(queue, backdate_row):
    engine, actor, kind = queue
    job_id = _enqueue(engine, actor)
    stale = _claim(engine, kind)
    _lapse(backdate_row, job_id, 61)
    assert _call(engine, job_queue.reap) == 1
    current = _claim(engine, kind)

    assert current.attempt == 2 and current.token != stale.token
    assert _call(engine, job_queue.heartbeat, stale) == "lease_lost"
    assert _call(engine, job_queue.finish, stale, "succeeded") is None
    assert _call(engine, job_queue.release, stale, "flaky") is None
    with create_engine(engine.url).connect() as science, Session(engine) as db:
        assert not job_backends.register_backend(db, stale, science, "fermplot-probe")
    assert _stored(engine, job_id).lease_token == current.token

    before = _stored(engine, job_id).lease_expires_at
    assert _call(engine, job_queue.heartbeat, current) is None
    assert _stored(engine, job_id).lease_expires_at > before
    assert _call(engine, job_queue.finish, current, "succeeded") == "succeeded"


def test_a_lapsed_lease_requeues_only_once_its_backend_is_gone_then_fails_at_the_limit(
    queue, backdate_row, monkeypatch
):
    engine, actor, kind = queue
    job_id = _enqueue(engine, actor)
    waiting = _enqueue(engine, actor)
    claimed = _claim(engine, kind)
    science = create_engine(engine.url).connect()
    assert _call(engine, job_backends.register_backend, claimed, science, "fermplot-probe")
    _lapse(backdate_row, job_id, 61)

    with monkeypatch.context() as unconfirmed:
        unconfirmed.setattr(job_queue, "stop_registered_backend", lambda *_a, **_k: False)
        assert _call(engine, job_queue.reap) == 0
    held = _stored(engine, job_id)
    assert (held.state, held.backend_pid is not None) == ("running", True)
    assert _claim(engine, kind) is None

    assert _call(engine, job_queue.reap) == 1
    requeued = _stored(engine, job_id)
    assert (requeued.state, requeued.backend_pid, requeued.attempt_count) == ("queued", None, 1)
    with Session(engine) as db:
        assert (
            db.scalar(
                text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": held.backend_pid},
            )
            == 0
        )
    science.invalidate()

    again = _claim(engine, kind)
    assert (again.job_id, again.attempt) == (job_id, 2)
    _lapse(backdate_row, job_id, 61)
    assert _call(engine, job_queue.reap) == 1
    failed = _stored(engine, job_id)
    assert (failed.state, failed.error_code) == ("failed", "lease_expired")
    assert _claim(engine, kind).job_id == waiting


def test_a_row_is_backdated_while_a_heartbeat_holds_it(queue, backdate_row):
    """A backdate that arrives between a heartbeat's row lock and its update waits for it."""
    engine, actor, kind = queue
    job_id = _enqueue(engine, actor)
    claimed = _claim(engine, kind)
    claimed_at = _stored(engine, job_id).claimed_at

    def backdate_waits() -> bool:
        with Session(engine) as db:
            return db.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted"
                    " AND relation = 'jobs'::regclass AND database ="
                    " (SELECT oid FROM pg_database WHERE datname = current_database()))"
                )
            )

    with Session(engine) as db:
        db.execute(select(Job).where(Job.id == job_id).with_for_update())
        backdate = started_thread(_lapse, backdate_row, job_id, 5)
        wait_until(backdate_waits)
        refusal = job_queue.heartbeat(db, claimed)
        db.commit()
    backdate.join(30)

    assert not backdate.is_alive()
    assert refusal is None
    assert _stored(engine, job_id).claimed_at == claimed_at - timedelta(seconds=5)


def test_a_passed_deadline_fails_the_job_while_attempts_remain(queue, backdate_row):
    engine, actor, _ = queue
    long_lease = register_kind(
        JobKind(
            name="slow_probe",
            body=lambda *_args, **_kwargs: None,
            policy=FamilyPolicy(
                max_attempts=3,
                lease_seconds=600,
                sql_deadline_seconds=30,
                wall_deadline_seconds=120,
            ),
        )
    )
    job_id = _enqueue(engine, actor, kind="slow_probe")
    claimed = _claim(engine, long_lease)
    _lapse(backdate_row, job_id, 121)

    assert _call(engine, job_queue.heartbeat, claimed) == "deadline_exceeded"
    assert _call(engine, job_queue.reap) == 1
    failed = _stored(engine, job_id)
    assert (failed.state, failed.error_code, failed.attempt_count) == (
        "failed",
        "deadline_exceeded",
        1,
    )


def test_release_requeues_a_retryable_failure_and_fails_any_other(queue):
    engine, actor, kind = queue
    job_id = _enqueue(engine, actor)

    assert _call(engine, job_queue.release, _claim(engine, kind), "flaky") == "queued"
    assert (
        _call(engine, job_queue.release, _claim(engine, kind), "flaky", detail={"rows": 3})
        == "failed"
    )
    failed = _stored(engine, job_id)
    assert (failed.attempt_count, failed.error_code, failed.error_detail) == (
        2,
        "flaky",
        {"rows": 3},
    )

    other = _enqueue(engine, actor)
    assert _call(engine, job_queue.release, _claim(engine, kind), "broken") == "failed"
    assert _stored(engine, other).attempt_count == 1


def test_release_ends_a_job_whose_bound_ran_out_as_reap_would(queue, backdate_row):
    engine, actor, kind = queue
    long_lease = register_kind(
        JobKind(
            name="slow_probe",
            body=lambda *_args, **_kwargs: None,
            policy=FamilyPolicy(
                max_attempts=3,
                lease_seconds=600,
                sql_deadline_seconds=30,
                wall_deadline_seconds=120,
            ),
            retryable=frozenset({"flaky"}),
        )
    )
    overdue = _enqueue(engine, actor, kind="slow_probe")
    claimed = _claim(engine, long_lease)
    _lapse(backdate_row, overdue, 121)
    assert _call(engine, job_queue.release, claimed, "flaky", detail={"rows": 3}) == "failed"
    failed = _stored(engine, overdue)
    assert (failed.error_code, failed.error_detail) == ("deadline_exceeded", None)

    lapsed = _enqueue(engine, actor)
    claimed = _claim(engine, kind)
    _lapse(backdate_row, lapsed, 61)
    assert _call(engine, job_queue.release, claimed, "broken") == "queued"
    assert _stored(engine, lapsed).attempt_count == 1


def test_a_finished_job_keeps_its_slot_until_its_backend_is_gone(queue):
    engine, actor, kind = queue
    job_id = _enqueue(engine, actor)
    waiting = _enqueue(engine, actor)
    claimed = _claim(engine, kind)
    science = create_engine(engine.url).connect()
    assert _call(engine, job_backends.register_backend, claimed, science, "fermplot-probe")

    assert (
        _call(engine, job_queue.finish, claimed, "succeeded", backend_confirmed=False)
        == "succeeded"
    )
    assert _claim(engine, kind) is None

    assert _call(engine, job_queue.reap) == 1
    science.invalidate()
    assert _stored(engine, job_id).backend_pid is None
    assert _claim(engine, kind).job_id == waiting


def test_cancel_ends_a_queued_job_at_once_and_a_running_one_through_its_heartbeat(queue):
    engine, actor, kind = queue
    queued = _enqueue(engine, actor)

    assert _cancel(engine, actor, queued).state == "cancelled"
    assert _claim(engine, kind) is None

    running = _enqueue(engine, actor)
    claimed = _claim(engine, kind)
    marked = _cancel(engine, actor, running)
    assert (marked.state, marked.cancel_requested_at is not None) == ("running", True)
    assert _cancel(engine, actor, running).control_revision == marked.control_revision
    assert _call(engine, job_queue.heartbeat, claimed) == "cancelled"
    with Session(engine) as db, pytest.raises(JobRefused) as refused:
        job_queue.finish(db, claimed, "succeeded")
    assert refused.value.code == "cancelled"
    assert _call(engine, job_queue.release, claimed, "flaky") == "cancelled"
    assert _stored(engine, running).finished_at is not None


def test_a_dedupe_key_admits_one_live_job_and_another_once_it_has_finished(queue):
    engine, actor, kind = queue
    keyed = NewJob(kind="probe", max_attempts=1, dedupe_key="run-7")
    (first,) = _enqueue(engine, actor, keyed)

    with pytest.raises(JobAlreadyLive) as refused:
        _enqueue(engine, actor, NewJob(kind="probe", max_attempts=1, dedupe_key="run-7"))
    assert refused.value.detail == {
        "code": "job_already_live",
        "job_kind": "probe",
        "dedupe_key": "run-7",
        "job_id": str(first),
    }
    with pytest.raises(JobAlreadyLive):
        _enqueue(
            engine,
            actor,
            NewJob(kind="probe", max_attempts=1, dedupe_key="run-8"),
            NewJob(kind="probe", max_attempts=1, dedupe_key="run-8"),
        )
    with Session(engine) as db:
        assert db.query(Job).count() == 1

    assert _call(engine, job_queue.finish, _claim(engine, kind), "succeeded") == "succeeded"
    (second,) = _enqueue(engine, actor, NewJob(kind="probe", max_attempts=1, dedupe_key="run-7"))
    assert second != first


def test_a_kinds_hooks_admit_each_claim_and_see_each_freed_slot(queue):
    engine, actor, _ = queue
    refused_id = _enqueue(engine, actor, kind="hooked")
    admitted_id = _enqueue(engine, actor, kind="hooked")
    freed = []
    hooked = register_kind(
        JobKind(
            name="hooked",
            body=lambda *_args, **_kwargs: None,
            policy=_POLICY,
            admit=lambda _db, job: job.id != refused_id,
            release=lambda _db, job: freed.append(job.id),
        )
    )

    claimed = _claim(engine, hooked)

    assert claimed.job_id == admitted_id
    assert _stored(engine, refused_id).state == "queued"
    assert _call(engine, job_queue.finish, claimed, "succeeded") == "succeeded"
    assert freed == [admitted_id]


_RUNNING = (
    "state = 'running', attempt_count = 1, control_revision = control_revision + 1, "
    "lease_token = uuid_generate_v4(), lease_owner = 'sql', claimed_at = now(), "
    "lease_expires_at = now() + interval '1 minute'"
)
_FAILED_WITHOUT_A_CODE = (
    "state = 'failed', finished_at = now(), lease_token = NULL, lease_owner = NULL, "
    "claimed_at = NULL, lease_expires_at = NULL, "
    "sql_deadline_at = NULL, wall_deadline_at = NULL, control_revision = control_revision + 1"
)


@pytest.mark.parametrize(
    ("state", "statement"),
    [
        ("queued", "state = 'succeeded', finished_at = now(), control_revision = 1"),
        ("queued", "state = 'running', control_revision = 1"),
        ("queued", _RUNNING.replace("attempt_count = 1", "attempt_count = 2")),
        ("queued", _RUNNING.replace("control_revision + 1", "control_revision")),
        ("queued", "kind = 'other'"),
        ("queued", "receipt_id = uuid_generate_v4()"),
        ("queued", "attempt_count = 1"),
        ("queued", "control_revision = 5"),
        ("queued", "backend_pid = 1, backend_start = now(), backend_application_name = 'x'"),
        ("running", "lease_token = uuid_generate_v4()"),
        ("running", "lease_expires_at = lease_expires_at - interval '1 second'"),
        ("running", "wall_deadline_at = wall_deadline_at + interval '1 hour'"),
        ("running", "state = 'queued', control_revision = control_revision + 1"),
        ("running", _FAILED_WITHOUT_A_CODE),
        ("succeeded", "state = 'queued', finished_at = NULL"),
        ("succeeded", "error_detail = '{}'"),
    ],
)
def test_the_database_refuses_an_illegal_job_update_made_by_plain_sql(queue, state, statement):
    engine, actor, kind = queue
    job_id = _enqueue(engine, actor)
    if state != "queued":
        claimed = _claim(engine, kind)
    if state == "succeeded":
        _call(engine, job_queue.finish, claimed, "succeeded")
    before = _stored(engine, job_id)

    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text(f"UPDATE jobs SET {statement} WHERE id = :id"), {"id": job_id})

    after = _stored(engine, job_id)
    assert (after.state, after.control_revision, after.lease_token) == (
        before.state,
        before.control_revision,
        before.lease_token,
    )


def test_plain_sql_may_make_a_declared_move(queue):
    engine, actor, _ = queue
    job_id = _enqueue(engine, actor)

    with engine.begin() as connection:
        connection.execute(text(f"UPDATE jobs SET {_RUNNING} WHERE id = :id"), {"id": job_id})

    assert _stored(engine, job_id).state == "running"
