"""Every reader names a claim's lapse the same way: whichever bound ran out first."""

from dataclasses import replace
from datetime import timedelta
from time import monotonic

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.domain import Job
from app.workers import job_queue
from app.workers.artifact_control import ARTIFACT_KIND
from app.workers.job_queue import JobRefused, transact
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    claim_materialization,
)
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import (
    _queued_jobs,
    claimed_job,
    response_job,
    response_job_loop,
    response_kind,
    run_claimed,
    settled_moves,
)
from tests.response_fixtures import backdate_attempt as backdate_attempt
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import retained_allowance

pytestmark = pytest.mark.integration

CLAIMED_AGO = timedelta(seconds=1000)
BOUNDS = {
    "lease_first": dict(lease_seconds=100, sql_deadline_seconds=200, wall_deadline_seconds=300),
    "deadline_first": dict(lease_seconds=300, sql_deadline_seconds=100, wall_deadline_seconds=200),
    "tie": dict(lease_seconds=200, sql_deadline_seconds=100, wall_deadline_seconds=200),
}
NAMED = {
    "lease_first": "lease_expired",
    "deadline_first": "deadline_exceeded",
    "tie": "deadline_exceeded",
}
RECOVERED = pytest.mark.parametrize(
    "order,reason,state",
    [
        ("lease_first", "lease_expired", "queued"),
        ("deadline_first", "deadline_exceeded", "failed"),
        ("tie", "deadline_exceeded", "failed"),
    ],
)


def _lapsed_artifact_claim(series_study, backdate_row, order):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    bounded = replace(ARTIFACT_KIND, policy=replace(ARTIFACT_KIND.policy, **BOUNDS[order]))
    claim = claim_materialization(series_study.engine, bounded)
    backdate_row(
        "jobs",
        claim.job_id,
        CLAIMED_AGO,
        "claimed_at",
        "lease_expires_at",
        "sql_deadline_at",
        "wall_deadline_at",
    )
    return series_study.engine, claim


@pytest.mark.parametrize("order", BOUNDS)
def test_the_response_publication_fence_names_the_bound_that_ran_out_first(
    responses, backdate_attempt, tmp_path, order
):
    engine, claim = claimed_job(responses, **BOUNDS[order])
    backdate_attempt(Job, claim.job_id, CLAIMED_AGO)
    retained_allowance(engine, tmp_path)

    refused = run_claimed(
        claim,
        database_url=engine.url.render_as_string(hide_password=False),
        storage_root=tmp_path,
    )

    assert refused is not None and refused.code == NAMED[order]
    subject, job = response_job(engine)
    assert (job.state, subject.analysis_run_id) == ("running", None)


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
        moved = (
            db.execute(
                text(
                    "SELECT after_json->>'attempt_outcome' FROM audit_logs"
                    " WHERE target_type = 'artifact_request' AND target_id = :id"
                    " AND actor = 'job-worker'"
                ),
                {"id": str(claim.job_id)},
            )
            .scalars()
            .all()
        )
    assert (job.state, moved) == (state, [reason])


def test_a_job_at_its_local_deadline_names_an_earlier_lease_lapse(responses, tmp_path):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)

    def past_its_deadline(_claim, *, stop, wall_deadline_monotonic):
        stop.wait(max(wall_deadline_monotonic - monotonic(), 0) + 0.2)
        raise JobRefused("deadline_exceeded")

    kind = response_kind(
        lease_seconds=1, heartbeat_seconds=100, sql_deadline_seconds=2, wall_deadline_seconds=3
    )
    loop = response_job_loop(
        engine, tmp_path, past_its_deadline, kind=kind, exit_process=lambda _code: None
    )
    assert loop.run_once() is True

    _, job = response_job(engine)
    assert (job.state, job.attempt_count) == ("queued", 1)
    assert settled_moves(engine, job.id) == [("queued", "lease_expired")]
