"""Every reader names an attempt's lapse the same way: whichever bound ran out first."""

from dataclasses import replace
from datetime import timedelta
from threading import Event
from time import monotonic

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.domain import Job, ResponseJob, ResponseJobAttempt
from app.workers import job_queue, response_watchdog
from app.workers.artifact_control import ARTIFACT_KIND
from app.workers.job_consumers import RESPONSE_CONSUMER
from app.workers.job_queue import transact
from app.workers.response_control import AttemptRefused, ResponseAttemptGuard
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    claim_materialization,
)
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import _claim, _queued_jobs, response_job_loop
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
        ("lease_first", "lease_expired", "queued"),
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


def _lapsed_artifact_claim(series_study, backdate_row, order):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    bounded = replace(ARTIFACT_KIND, policy=replace(ARTIFACT_KIND.policy, **BOUNDS[order]))
    claim = claim_materialization(series_study.engine, bounded)
    backdate_row(
        "jobs", claim.job_id, CLAIMED_AGO,
        "claimed_at", "lease_expires_at", "sql_deadline_at", "wall_deadline_at",
    )
    return series_study.engine, claim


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
    responses, backdate_attempt, order, reason, state
):
    engine, claimed = _lapsed_response_attempt(responses, backdate_attempt, order)

    assert response_watchdog.ResponseWatchdog(engine).run_once() == 1

    with Session(engine) as db:
        assert db.get_one(ResponseJobAttempt, claimed.attempt_id).terminal_reason == reason
        assert db.get_one(ResponseJob, claimed.job_id).state == state


@pytest.mark.parametrize("order", BOUNDS)
def test_an_artifact_heartbeat_names_the_bound_that_ran_out_first(
    series_study, backdate_row, order
):
    engine, claim = _lapsed_artifact_claim(series_study, backdate_row, order)

    assert transact(engine, lambda db: job_queue.heartbeat(db, claim)) == NAMED[order]


@RECOVERED
def test_the_reaper_names_an_artifact_claims_first_lapse(
    series_study, backdate_row, order, reason, state
):
    engine, claim = _lapsed_artifact_claim(series_study, backdate_row, order)

    assert transact(engine, job_queue.reap) == 1

    with Session(engine) as db:
        job = db.get_one(Job, claim.job_id)
        moved = db.execute(
            text(
                "SELECT after_json->>'attempt_outcome' FROM audit_logs"
                " WHERE target_type = 'artifact_request' AND target_id = :id"
                " AND actor = 'job-worker'"
            ),
            {"id": str(claim.job_id)},
        ).scalars().all()
    assert (job.state, moved) == (state, [reason])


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
