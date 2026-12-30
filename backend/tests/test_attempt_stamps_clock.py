"""A job stamps its finish and its cancel on the database clock."""

from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Job
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    cancel_request,
    release_materialization,
)
from tests.artifact_fixtures import claim_materialization as _claim
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import database_clock, skewed_application_clock
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


def _queued_request(study) -> UUID:
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    return UUID(accepted.json()["result"]["id"])


def _job(engine, job_id):
    with Session(engine) as db:
        return db.get_one(Job, job_id)


def test_failed_and_cancelled_jobs_stamp_the_database_clock(series_study, monkeypatch):
    engine = series_study.engine
    _queued_request(series_study)
    failed = _claim(engine)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        assert release_materialization(engine, failed, "internal_error") == "failed"
    assert before <= _job(engine, failed.job_id).finished_at <= database_clock(engine)

    _queued_request(series_study)
    claim = _claim(engine)
    queued = _queued_request(series_study)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        cancel_request(series_study, queued)
        cancel_request(series_study, claim.job_id)
    after = database_clock(engine)
    unclaimed = _job(engine, queued)
    assert before <= unclaimed.cancel_requested_at == unclaimed.finished_at <= after
    assert before <= _job(engine, claim.job_id).cancel_requested_at <= after
