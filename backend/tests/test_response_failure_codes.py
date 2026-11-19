"""A response job fails only with a code its public read declares."""

import pytest

from app.core.job_status import JobState
from app.core.response_job_status import ResponseFailureCode
from app.workers import job_queue, response_control
from app.workers.job_queue import JobRefused, transact
from tests.response_fixtures import _queued_jobs, claim_response, release_claim, run_claimed
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _fail(engine, code: str) -> str:
    claim = claim_response(engine)
    state = transact(
        engine, lambda db: job_queue.finish(db, claim, JobState.FAILED, error_code=code)
    )
    assert state == "failed"
    return str(claim.job_id)


def _failure_codes(client, experiment_id) -> dict[str, str | None]:
    listed = client.get(f"/api/experiments/{experiment_id}/response-jobs")
    assert listed.status_code == 200, listed.text
    return {job["id"]: job["failure_code"] for job in listed.json()["jobs"]}


def test_a_job_failed_with_each_declared_code_reads_back_through_the_api(responses):
    client, engine, _actor, catalogue = responses
    codes = sorted(ResponseFailureCode)
    experiment_id = _queued_jobs(client, engine, catalogue, runs=len(codes))

    failed = {_fail(engine, code): code for code in codes}

    assert _failure_codes(client, experiment_id) == failed


def test_a_refusal_with_an_undeclared_code_fails_the_job_as_an_internal_error(
    responses, monkeypatch, tmp_path
):
    client, engine, _actor, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)

    def refuse(*_args, **_kwargs):
        raise JobRefused("cap_not_applied")

    monkeypatch.setattr(response_control, "reserve_scientific_storage", refuse)
    claim = claim_response(engine)
    refused = run_claimed(
        claim,
        database_url=engine.url.render_as_string(hide_password=False),
        storage_root=tmp_path,
    )

    assert refused.code == "internal_error"
    assert release_claim(engine, claim, refused.code) == "failed"
    assert _failure_codes(client, experiment_id) == {str(claim.job_id): "internal_error"}
