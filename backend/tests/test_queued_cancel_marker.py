"""A queued response job or materialization request never carries a cancel marker."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ArtifactMaterializationRequest, ResponseJob
from tests.artifact_fixtures import series_study as series_study
from tests.migration_fixtures import _refused
from tests.response_fixtures import _queued_jobs, claimed_job, finalize_proven
from tests.response_fixtures import responses as responses
from tests.test_attempt_stamps_clock import _cancel as cancel_request
from tests.test_attempt_stamps_clock import _claim as claim_request
from tests.test_attempt_stamps_clock import _finalize, _queued_request
from tests.test_response_finish_clock import _cancel as cancel_job

pytestmark = [pytest.mark.core, pytest.mark.integration]

STRAND = (
    "UPDATE {} SET cancel_requested_at = now(), control_revision = control_revision + 1"
    " WHERE id = :id"
)


def _state(engine, model, row_id):
    with Session(engine) as db:
        row = db.get_one(model, row_id)
        return row.state, row.finished_at is not None


def test_a_queued_job_refuses_a_bare_cancel_marker_and_cancelling_finishes_it(responses):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    job_id = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"][0]["id"]

    assert _refused(engine, STRAND.format("response_jobs"), {"id": job_id}) == (
        "23514",
        "chk_response_jobs_queued_uncancelled",
    )
    cancel_job(client, job_id)
    assert _state(engine, ResponseJob, job_id) == ("cancelled", True)


def test_a_cancel_requested_job_whose_attempt_is_lost_is_cancelled_not_requeued(responses):
    engine, claimed = claimed_job(responses)
    cancel_job(responses[0], claimed.job_id)

    assert finalize_proven(engine, claimed, "supervisor_lost") == "cancelled"
    assert _state(engine, ResponseJob, claimed.job_id) == ("cancelled", True)


def test_a_queued_request_refuses_a_bare_cancel_marker_and_cancelling_finishes_it(series_study):
    engine = series_study.engine
    request_id = _queued_request(series_study)

    assert _refused(
        engine, STRAND.format("artifact_materialization_requests"), {"id": request_id}
    ) == ("23514", "chk_artifact_requests_queued_uncancelled")
    cancel_request(series_study, request_id)
    assert _state(engine, ArtifactMaterializationRequest, request_id) == ("cancelled", True)


def test_a_cancel_requested_request_whose_attempt_is_lost_is_cancelled_not_requeued(
    series_study,
):
    engine = series_study.engine
    _queued_request(series_study)
    claim = claim_request(engine)
    cancel_request(series_study, claim.request_id)

    with Session(engine) as db:
        assert _finalize(
            db, request_id=claim.request_id, attempt_id=claim.attempt_id, token=claim.token,
            code="supervisor_lost", exit_confirmed=True, backend_confirmed=True,
        ) == "cancelled"
        db.commit()
    assert _state(engine, ArtifactMaterializationRequest, claim.request_id) == ("cancelled", True)
