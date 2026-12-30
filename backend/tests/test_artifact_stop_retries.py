"""A stop signal retries an artifact request unless the request was cancelled."""

from threading import Event
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, Job
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    cancel_request,
    claim_materialization,
    materialize,
    release_materialization,
)
from tests.artifact_fixtures import series_study as series_study

pytestmark = pytest.mark.integration


def _released_request(series_study, *, cancel: bool, code: str | None = None):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    request_id = UUID(_async_refresh(series_study, artifact_id).json()["result"]["id"])
    claim = claim_materialization(series_study.engine)
    assert claim is not None
    if cancel:
        cancel_request(series_study, request_id)
    if code is None:
        stop = Event()
        stop.set()
        code = materialize(claim, series_study.engine, stop)
    state = release_materialization(series_study.engine, claim, code)
    with Session(series_study.engine) as db:
        moves = db.execute(
            select(AuditLog.actor, AuditLog.before_json, AuditLog.after_json).where(
                AuditLog.target_type == "artifact_request",
                AuditLog.target_id == str(request_id),
                AuditLog.actor == "job-worker",
            )
        ).all()
        transitions = []
        for _, before, after in moves:
            assert before is not None and after is not None
            transitions.append((before["state"], after["state"], after["attempt_outcome"]))
        return state, db.get_one(Job, request_id).error_code, transitions


def test_a_stopped_body_of_a_cancelled_request_ends_cancelled(series_study):
    assert _released_request(series_study, cancel=True) == (
        "cancelled",
        None,
        [("running", "cancelled", "worker_stopped")],
    )
