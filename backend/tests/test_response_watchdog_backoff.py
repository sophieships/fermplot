"""A lapsed lease under a live supervisor neither stops its child nor fails its job."""

from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ResponseJob, ResponseJobAttempt
from app.workers import response_watchdog
from app.workers.response_control import (
    AttemptRefused,
    ResponseAttemptGuard,
    finalize_attempt,
    record_child_identity,
)
from tests.response_fixtures import HOST, _claim, _queued_jobs, clock_after
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


def _running_child(engine, catalogue, client):
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=1)
        assert record_child_identity(db, claimed, child_pid=4242, child_start_ticks=1)
    return claimed


def test_the_watchdog_leaves_a_live_supervisors_child_running_after_a_lease_lapse(
    responses, monkeypatch
):
    client, engine, _, catalogue = responses
    claimed = _running_child(engine, catalogue, client)
    signalled = []
    child = SimpleNamespace(
        terminate=lambda **_: signalled.append("terminate") or True,
        close=lambda: None,
    )
    monkeypatch.setattr(response_watchdog.ChildHandle, "open", lambda *_: child)
    monkeypatch.setattr(response_watchdog, "supervisor_alive", lambda *_: True)

    assert response_watchdog.ResponseWatchdog(
        engine, host=HOST, now=clock_after(1.5)
    ).run_once() == 0

    assert signalled == []
    with Session(engine) as db:
        attempt = db.get_one(ResponseJobAttempt, claimed.attempt_id)
        assert attempt.finished_at is None and attempt.released_at is None
        assert db.get_one(ResponseJob, claimed.job_id).state == "running"


def test_a_child_stopped_by_the_runtime_requeues_its_job(responses):
    client, engine, _, catalogue = responses
    claimed = _running_child(engine, catalogue, client)
    stop = Event()
    stop.set()
    guard = ResponseAttemptGuard(
        engine, claimed, stop=stop, wall_deadline_monotonic=monotonic() + 600
    )
    with pytest.raises(AttemptRefused) as refused:
        guard.check_active()

    with Session(engine) as db:
        state = finalize_attempt(
            db,
            job_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            token=claimed.token,
            code=refused.value.code,
            exit_confirmed=True,
            backend_confirmed=True,
            actor_name="response-supervisor",
        )
        db.commit()
        job = db.get_one(ResponseJob, claimed.job_id)
    assert (state, job.failure_code) == ("queued", None)
