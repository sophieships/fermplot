"""Every reader names an attempt's lapse the same way: whichever bound ran out first."""

from datetime import timedelta
from threading import Event

import pytest
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.models.domain import (
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ResponseJob,
    ResponseJobAttempt,
)
from app.workers import artifact_control, response_control, response_supervisor, response_watchdog
from app.workers.artifact_control import claim_next_request
from app.workers.artifact_supervisor import ARTIFACT_CONSUMER
from app.workers.response_control import AttemptRefused, ResponseAttemptGuard
from app.workers.response_supervisor import response_consumer
from tests.artifact_fixtures import HOST as ARTIFACT_HOST
from tests.artifact_fixtures import _async_refresh, _created_artifact, _timeseries_spec
from tests.artifact_fixtures import series_study as series_study
from tests.response_containment_fixtures import _attempt, _job, scripted_child
from tests.response_fixtures import HOST, _claim, _queued_jobs
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

CLAIMED_AGO = timedelta(seconds=1000)
BOUNDS = {
    "lease_first": dict(lease_seconds=100, sql_deadline_seconds=200, wall_deadline_seconds=300),
    "deadline_first": dict(lease_seconds=300, sql_deadline_seconds=100, wall_deadline_seconds=200),
    "tie": dict(lease_seconds=200, sql_deadline_seconds=100, wall_deadline_seconds=200),
}
NAMED = {"lease_first": "lease_expired", "deadline_first": "deadline_exceeded", "tie": "deadline_exceeded"}


def _backdate(monkeypatch, module) -> None:
    claimed_at = utc_now() - CLAIMED_AGO
    monkeypatch.setattr(module, "utc_now", lambda: claimed_at)


def _lapsed_response_attempt(responses, monkeypatch, order):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    _backdate(monkeypatch, response_control)
    with Session(engine) as db:
        claimed = _claim(db, **BOUNDS[order])
    monkeypatch.undo()
    return engine, claimed


def _lapsed_artifact_attempt(series_study, monkeypatch, order):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    _backdate(monkeypatch, artifact_control)
    with Session(series_study.engine) as db:
        claim = claim_next_request(
            db, host=ARTIFACT_HOST, supervisor_pid=4243, supervisor_start_ticks=7, **BOUNDS[order]
        )
    monkeypatch.undo()
    return series_study.engine, claim


def _orphaned(monkeypatch) -> None:
    monkeypatch.setattr(response_watchdog, "supervisor_alive", lambda *_: False)


@pytest.mark.parametrize("order", BOUNDS)
def test_a_response_heartbeat_names_the_bound_that_ran_out_first(responses, monkeypatch, order):
    engine, claimed = _lapsed_response_attempt(responses, monkeypatch, order)
    consumer = response_consumer(storage_root=None, max_retained_bytes=1)

    assert consumer.heartbeat(engine, claimed, 120) == NAMED[order]


@pytest.mark.parametrize("order", BOUNDS)
def test_the_publication_fence_names_the_bound_that_ran_out_first(responses, monkeypatch, order):
    engine, claimed = _lapsed_response_attempt(responses, monkeypatch, order)
    guard = ResponseAttemptGuard(engine, claimed, stop=Event(), wall_deadline_monotonic=1e12)

    with Session(engine) as db, pytest.raises(AttemptRefused) as refused:
        guard.fence_publication(db)
    assert refused.value.code == NAMED[order]


@pytest.mark.parametrize(
    "order,reason,state",
    [
        ("lease_first", "supervisor_lost", "queued"),
        ("deadline_first", "deadline_exceeded", "failed"),
        ("tie", "deadline_exceeded", "failed"),
    ],
)
def test_the_watchdog_names_the_bound_that_ran_out_first(
    responses, monkeypatch, order, reason, state
):
    engine, claimed = _lapsed_response_attempt(responses, monkeypatch, order)
    _orphaned(monkeypatch)

    assert response_watchdog.ResponseWatchdog(engine, host=HOST).run_once() == 1

    with Session(engine) as db:
        assert db.get_one(ResponseJobAttempt, claimed.attempt_id).terminal_reason == reason
        assert db.get_one(ResponseJob, claimed.job_id).state == state


@pytest.mark.parametrize("order", BOUNDS)
def test_an_artifact_heartbeat_names_the_bound_that_ran_out_first(
    series_study, monkeypatch, order
):
    engine, claim = _lapsed_artifact_attempt(series_study, monkeypatch, order)

    assert ARTIFACT_CONSUMER.heartbeat(engine, claim, 120) == NAMED[order]


@pytest.mark.parametrize(
    "order,reason,state",
    [
        ("lease_first", "supervisor_lost", "queued"),
        ("deadline_first", "deadline_exceeded", "failed"),
        ("tie", "deadline_exceeded", "failed"),
    ],
)
def test_the_watchdog_names_an_artifact_attempts_first_lapse(
    series_study, monkeypatch, order, reason, state
):
    engine, claim = _lapsed_artifact_attempt(series_study, monkeypatch, order)
    _orphaned(monkeypatch)

    assert response_watchdog.ResponseWatchdog(engine, host=ARTIFACT_HOST).run_once() == 1

    with Session(engine) as db:
        attempt = db.get_one(ArtifactMaterializationAttempt, claim.attempt_id)
        assert attempt.terminal_reason == reason
        assert db.get_one(ArtifactMaterializationRequest, claim.request_id).state == state


def test_a_supervisor_at_its_local_deadline_names_an_earlier_lease_lapse(
    responses, monkeypatch, tmp_path
):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    with scripted_child(monkeypatch, response_supervisor):
        supervisor = response_supervisor.ResponseSupervisor(
            engine,
            host=HOST,
            consumer=response_consumer(tmp_path, 1024),
            lease_seconds=1,
            heartbeat_seconds=100,
            sql_deadline_seconds=2,
            wall_deadline_seconds=3,
        )
        assert supervisor.run_once() is True

    attempt = _attempt(engine, experiment_id)
    assert attempt.terminal_reason == "lease_expired"
    assert _job(engine, experiment_id).state == "queued"
