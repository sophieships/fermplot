"""A response job and its attempt finish on the database clock, not the application host's."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ResponseJob, ResponseJobAttempt
from tests.response_fixtures import (
    _claim,
    _queued_jobs,
    claimed_job,
    database_clock,
    finalize_proven,
    skewed_application_clock,
)
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _stored(engine, claimed):
    with Session(engine) as db:
        return db.get_one(ResponseJob, claimed.job_id), db.get_one(
            ResponseJobAttempt, claimed.attempt_id
        )


def _cancel(client, job_id):
    detail = client.get(f"/api/response-jobs/{job_id}").json()
    cancelled = client.post(
        f"/api/response-jobs/{job_id}/cancel",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": detail["etag"]},
    )
    assert cancelled.status_code == 200, cancelled.text


def test_a_failed_attempt_finishes_its_job_on_the_database_clock(responses, monkeypatch):
    engine, claimed = claimed_job(responses)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        assert finalize_proven(engine, claimed, "internal_error") == "failed"
    after = database_clock(engine)

    job, attempt = _stored(engine, claimed)
    assert before <= attempt.finished_at <= job.finished_at <= after
    assert attempt.released_at == attempt.exit_confirmed_at == attempt.finished_at


def test_cancelled_jobs_finish_on_the_database_clock(responses, monkeypatch):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=2)
    with Session(engine) as db:
        claimed = _claim(db)
    jobs = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    queued = next(job["id"] for job in jobs if job["id"] != str(claimed.job_id))
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        _cancel(client, queued)
        _cancel(client, claimed.job_id)
        assert finalize_proven(engine, claimed, "cancelled") == "cancelled"
    after = database_clock(engine)

    with Session(engine) as db:
        unclaimed = db.get_one(ResponseJob, queued)
    assert before <= unclaimed.cancel_requested_at <= unclaimed.finished_at <= after
    job, attempt = _stored(engine, claimed)
    assert before <= job.cancel_requested_at == attempt.cancel_requested_at
    assert job.cancel_requested_at <= attempt.finished_at <= job.finished_at <= after
