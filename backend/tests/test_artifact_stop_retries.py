"""A stop signal retries an artifact request unless the request was cancelled."""

from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ArtifactMaterializationRequest
from app.workers.artifact_child import run_attempt
from app.workers.artifact_control import claim_next_request, finalize_attempt
from tests.artifact_fixtures import (
    HOST,
    _async_refresh,
    _created_artifact,
    _database_url,
    _timeseries_spec,
)
from tests.artifact_fixtures import series_study as series_study

pytestmark = pytest.mark.integration


def _stopped_request(series_study, *, cancel: bool):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    request_id = UUID(_async_refresh(series_study, artifact_id).json()["result"]["id"])
    with Session(series_study.engine) as db:
        claim = claim_next_request(db, host=HOST, supervisor_pid=4243, supervisor_start_ticks=7)
    assert claim is not None
    if cancel:
        cancelled = series_study.client.post(
            f"/api/artifact-materialization-requests/{request_id}/cancel",
            headers={"Idempotency-Key": str(uuid4())},
        )
        assert cancelled.status_code == 200, cancelled.text
    stop = Event()
    stop.set()
    outcome = run_attempt(claim, database_url=_database_url(series_study.engine), stop=stop)
    with Session(series_study.engine) as db:
        state = finalize_attempt(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code=outcome["code"],
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
        request = db.get_one(ArtifactMaterializationRequest, request_id)
        return state, request.failure_code


def test_a_child_stopped_by_the_runtime_requeues_its_request(series_study):
    assert _stopped_request(series_study, cancel=False) == ("queued", None)


def test_a_stopped_child_of_a_cancelled_request_ends_cancelled(series_study):
    assert _stopped_request(series_study, cancel=True) == ("cancelled", None)
