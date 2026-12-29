"""Cancellation preconditions and no-op behavior on the shared job command."""

from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, Job
from tests.response_fixtures import claim_response, publish_next_response, release_claim
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = [pytest.mark.integration, pytest.mark.core]


def _cancel(study, etag: str | None):
    headers = {"Idempotency-Key": str(uuid4())}
    if etag is not None:
        headers["If-Match"] = etag
    return study.client.post(f"/api/response-jobs/{study.job_id}/cancel", headers=headers)


def _etag(study) -> str:
    return study.client.get(f"/api/response-jobs/{study.job_id}").json()["etag"]


def _reach(study, state: str) -> None:
    if state == "succeeded":
        publish_next_response(study)
        return
    claim = claim_response(study.engine)
    if state == "failed":
        assert release_claim(study.engine, claim, "internal_error") == "failed"
        return
    assert _cancel(study, _etag(study)).status_code == 200
    if state == "cancelled":
        assert release_claim(study.engine, claim, "cancelled") == "cancelled"


def _snapshot(study) -> tuple:
    with Session(study.engine) as db:
        job = db.get_one(Job, study.job_id)
        audits = db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.target_id == str(study.job_id))
        )
        return job.state, job.control_revision, job.cancel_requested_at, job.finished_at, audits


@pytest.mark.parametrize("state", ["succeeded", "failed", "cancelled", "running"])
def test_cancel_checks_the_revision_before_leaving_the_job_unchanged(retained_study, state):
    study = retained_study
    queued_etag = _etag(study)
    _reach(study, state)
    before = _snapshot(study)
    assert before[0] == state
    current_etag = _etag(study)
    assert current_etag != queued_etag

    missing = _cancel(study, None)
    stale = _cancel(study, queued_etag)
    unchanged = _cancel(study, current_etag)

    assert missing.status_code == 428
    assert missing.json()["detail"]["code"] == "precondition_required"
    assert stale.status_code == 412
    assert stale.json()["detail"] == {
        "code": "precondition_failed",
        "current_record_revision": str(before[1]),
        "etag": current_etag,
    }
    assert unchanged.status_code == 200, unchanged.text
    result = unchanged.json()["result"]
    assert (result["id"], result["control_revision"]) == (str(study.job_id), str(before[1]))
    assert _snapshot(study) == before
