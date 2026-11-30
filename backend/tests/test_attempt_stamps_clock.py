"""Materialization and preview jobs stamp their finish and cancel on the database clock."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Job
from app.services import response_preview as preview_service
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    materialize,
    release_materialization,
)
from tests.artifact_fixtures import claim_materialization as _claim
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import _admit, _consume, claim_preview, preview_job
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import database_clock, skewed_application_clock
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _queued_request(study) -> UUID:
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    return UUID(accepted.json()["result"]["id"])


def _cancel(study, request_id):
    cancelled = study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert cancelled.status_code == 200, cancelled.text


def _job(engine, job_id):
    with Session(engine) as db:
        return db.get_one(Job, job_id)


def test_a_published_materialization_finishes_on_the_database_clock(series_study, monkeypatch):
    engine = series_study.engine
    _queued_request(series_study)
    claim = _claim(engine)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        assert materialize(claim, engine) is None
    after = database_clock(engine)

    assert before <= _job(engine, claim.job_id).finished_at <= after


def test_a_failed_materialization_finishes_on_the_database_clock(series_study, monkeypatch):
    engine = series_study.engine
    _queued_request(series_study)
    claim = _claim(engine)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        assert release_materialization(engine, claim, "internal_error") == "failed"
    after = database_clock(engine)

    assert before <= _job(engine, claim.job_id).finished_at <= after


def test_cancelled_materializations_stamp_the_database_clock(series_study, monkeypatch):
    engine = series_study.engine
    _queued_request(series_study)
    claim = _claim(engine)
    queued = _queued_request(series_study)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        _cancel(series_study, queued)
        _cancel(series_study, claim.job_id)
    after = database_clock(engine)

    unclaimed = _job(engine, queued)
    assert before <= unclaimed.cancel_requested_at == unclaimed.finished_at <= after
    assert before <= _job(engine, claim.job_id).cancel_requested_at <= after


def test_a_consumed_preview_finishes_on_the_database_clock(previewable, monkeypatch, tmp_path):
    engine = previewable.engine
    _admit(previewable)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        finished = _consume(previewable, tmp_path)
    after = database_clock(engine)

    assert finished.state == "succeeded"
    assert before <= finished.finished_at <= after


def test_cancelled_previews_stamp_the_database_clock(previewable, monkeypatch):
    engine = previewable.engine
    claimed, queued = _admit(previewable, 2)
    assert claim_preview(engine).job_id == claimed
    before = database_clock(engine)
    with monkeypatch.context() as patch, Session(engine) as db:
        skewed_application_clock(patch)
        for job_id in (claimed, queued):
            preview_service.cancel_preview(db, previewable.actor.active_workspace.id, job_id)
        db.commit()
    after = database_clock(engine)

    unclaimed = preview_job(engine, queued)
    assert before <= unclaimed.cancel_requested_at == unclaimed.finished_at <= after
    assert before <= preview_job(engine, claimed).cancel_requested_at <= after
