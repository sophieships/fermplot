"""Every reader names an attempt's lapse the same way: whichever bound ran out first."""

from datetime import timedelta
from threading import Event
from time import monotonic

import pytest
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ResponseJob,
    ResponseJobAttempt,
)
from app.workers import response_watchdog
from app.workers.artifact_control import claim_next_request
from app.workers.job_consumers import ARTIFACT_CONSUMER, RESPONSE_CONSUMER
from app.workers.response_control import AttemptRefused, ResponseAttemptGuard
from tests.artifact_fixtures import HOST as ARTIFACT_HOST
from tests.artifact_fixtures import _async_refresh, _created_artifact, _timeseries_spec
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import HOST, _claim, _queued_jobs, response_job_loop
from tests.response_fixtures import backdate_attempt as backdate_attempt
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

CLAIMED_AGO = timedelta(seconds=1000)
BOUNDS = {
    "lease_first": dict(lease_seconds=100, sql_deadline_seconds=200, wall_deadline_seconds=300),
    "deadline_first": dict(lease_seconds=300, sql_deadline_seconds=100, wall_deadline_seconds=200),
    "tie": dict(lease_seconds=200, sql_deadline_seconds=100, wall_deadline_seconds=200),
}
NAMED = {"lease_first": "lease_expired", "deadline_first": "deadline_exceeded", "tie": "deadline_exceeded"}
RECOVERED = pytest.mark.parametrize(
    "order,reason,state",
    [
        ("lease_first", "supervisor_lost", "queued"),
        ("deadline_first", "deadline_exceeded", "failed"),
        ("tie", "deadline_exceeded", "failed"),
    ],
)


def _lapsed_response_attempt(responses, backdate_attempt, order):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, **BOUNDS[order])
    backdate_attempt(ResponseJobAttempt, claimed.attempt_id, CLAIMED_AGO)
    return engine, claimed


def _lapsed_artifact_attempt(series_study, backdate_attempt, order):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    with Session(series_study.engine) as db:
        claim = claim_next_request(
            db, host=ARTIFACT_HOST, supervisor_pid=4243, supervisor_start_ticks=7, **BOUNDS[order]
        )
    backdate_attempt(ArtifactMaterializationAttempt, claim.attempt_id, CLAIMED_AGO)
    return series_study.engine, claim


def _orphaned(monkeypatch) -> None:
    monkeypatch.setattr(response_watchdog, "supervisor_alive", lambda *_: False)


@pytest.mark.parametrize("order", BOUNDS)
def test_a_response_heartbeat_names_the_bound_that_ran_out_first(
    responses, backdate_attempt, order
):
    engine, claimed = _lapsed_response_attempt(responses, backdate_attempt, order)
    assert RESPONSE_CONSUMER.heartbeat(engine, claimed, 120) == NAMED[order]


@pytest.mark.parametrize("order", BOUNDS)
def test_the_publication_fence_names_the_bound_that_ran_out_first(
    responses, backdate_attempt, order
):
    engine, claimed = _lapsed_response_attempt(responses, backdate_attempt, order)
    guard = ResponseAttemptGuard(engine, claimed, stop=Event(), wall_deadline_monotonic=1e12)

    with Session(engine) as db, pytest.raises(AttemptRefused) as refused:
        guard.fence_publication(db)
    assert refused.value.code == NAMED[order]


@RECOVERED
def test_the_watchdog_names_the_bound_that_ran_out_first(
    responses, backdate_attempt, monkeypatch, order, reason, state
):
    engine, claimed = _lapsed_response_attempt(responses, backdate_attempt, order)
    _orphaned(monkeypatch)

    assert response_watchdog.ResponseWatchdog(engine, host=HOST).run_once() == 1

    with Session(engine) as db:
        assert db.get_one(ResponseJobAttempt, claimed.attempt_id).terminal_reason == reason
        assert db.get_one(ResponseJob, claimed.job_id).state == state


@pytest.mark.parametrize("order", BOUNDS)
def test_an_artifact_heartbeat_names_the_bound_that_ran_out_first(
    series_study, backdate_attempt, order
):
    engine, claim = _lapsed_artifact_attempt(series_study, backdate_attempt, order)

    assert ARTIFACT_CONSUMER.heartbeat(engine, claim, 120) == NAMED[order]


@RECOVERED
def test_the_watchdog_names_an_artifact_attempts_first_lapse(
    series_study, backdate_attempt, monkeypatch, order, reason, state
):
    engine, claim = _lapsed_artifact_attempt(series_study, backdate_attempt, order)
    _orphaned(monkeypatch)

    assert response_watchdog.ResponseWatchdog(engine, host=ARTIFACT_HOST).run_once() == 1

    with Session(engine) as db:
        attempt = db.get_one(ArtifactMaterializationAttempt, claim.attempt_id)
        assert attempt.terminal_reason == reason
        assert db.get_one(ArtifactMaterializationRequest, claim.request_id).state == state


def test_a_job_at_its_local_deadline_names_an_earlier_lease_lapse(responses, tmp_path):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)

    def past_its_deadline(_claimed, *, stop, wall_deadline_monotonic):
        stop.wait(max(wall_deadline_monotonic - monotonic(), 0) + 0.2)
        return {"outcome": "failed", "code": "deadline_exceeded"}

    loop = response_job_loop(
        engine, tmp_path, past_its_deadline, exit_process=lambda _code: None,
        lease_seconds=1, heartbeat_seconds=100, sql_deadline_seconds=2, wall_deadline_seconds=3,
    )
    assert loop.run_once() is True

    with Session(engine) as db:
        attempt = db.query(ResponseJobAttempt).one()
        assert attempt.terminal_reason == "lease_expired"
        assert db.get_one(ResponseJob, attempt.job_id).state == "queued"
