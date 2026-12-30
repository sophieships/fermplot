"""A response job finishes and records its cancellation on the database clock."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Job
from tests.response_fixtures import (
    _queued_jobs,
    claim_response,
    claimed_job,
    database_clock,
    release_claim,
    skewed_application_clock,
)
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


def _job(engine, job_id) -> Job:
    with Session(engine) as db:
        return db.get_one(Job, job_id)


def _cancel(client, job_id):
    detail = client.get(f"/api/response-jobs/{job_id}").json()
    cancelled = client.post(
        f"/api/response-jobs/{job_id}/cancel",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": detail["etag"]},
    )
    assert cancelled.status_code == 200, cancelled.text


def test_a_failed_claim_finishes_its_job_on_the_database_clock(responses, monkeypatch):
    engine, claim = claimed_job(responses)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        assert release_claim(engine, claim, "internal_error") == "failed"
    after = database_clock(engine)

    assert before <= _job(engine, claim.job_id).finished_at <= after
    unconditional = responses[0].post(
        f"/api/response-jobs/{claim.job_id}/cancel", headers={"Idempotency-Key": str(uuid4())}
    )
    assert unconditional.status_code == 428, unconditional.text


def test_cancelled_jobs_finish_on_the_database_clock(responses, monkeypatch):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=2)
    claim = claim_response(engine)
    jobs = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    queued = next(job["id"] for job in jobs if job["id"] != str(claim.job_id))
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        _cancel(client, queued)
        _cancel(client, claim.job_id)
        assert release_claim(engine, claim, "cancelled") == "cancelled"
    after = database_clock(engine)

    unclaimed = _job(engine, queued)
    assert before <= unclaimed.cancel_requested_at == unclaimed.finished_at <= after
    claimed = _job(engine, claim.job_id)
    assert before <= claimed.cancel_requested_at <= claimed.finished_at <= after
