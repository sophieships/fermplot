"""Materialization and preview attempts stamp their finish and cancel on the database clock."""

from functools import partial
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ScientificPreviewAttempt,
)
from app.services import artifact_requests
from app.services import response_preview as preview_service
from app.workers.artifact_control import claim_next_request, finalize_attempt
from tests.artifact_fixtures import (
    HOST,
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    materialize,
)
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import _admit, _claim_with_child, _consume, _only_preview
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import database_clock, skewed_application_clock
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

_finalize = partial(finalize_attempt, actor_name="artifact-test-supervisor")


def _queued_request(study) -> UUID:
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    return UUID(accepted.json()["result"]["id"])


def _claim(engine):
    with Session(engine) as db:
        return claim_next_request(db, host=HOST, supervisor_pid=4243, supervisor_start_ticks=7)


def _cancel(study, request_id):
    cancelled = study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert cancelled.status_code == 200, cancelled.text


def _artifact_rows(engine, claim):
    with Session(engine) as db:
        return db.get_one(ArtifactMaterializationRequest, claim.request_id), db.get_one(
            ArtifactMaterializationAttempt, claim.attempt_id
        )


def test_a_published_materialization_finishes_on_the_database_clock(series_study, monkeypatch):
    engine = series_study.engine
    _queued_request(series_study)
    claim = _claim(engine)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        assert materialize(claim, engine)["outcome"] == "published"
    after = database_clock(engine)

    request, _ = _artifact_rows(engine, claim)
    assert before <= request.finished_at <= after


def test_a_failed_materialization_finishes_on_the_database_clock(series_study, monkeypatch):
    engine = series_study.engine
    _queued_request(series_study)
    claim = _claim(engine)
    before = database_clock(engine)
    with monkeypatch.context() as patch, Session(engine) as db:
        skewed_application_clock(patch)
        assert _finalize(
            db, request_id=claim.request_id, attempt_id=claim.attempt_id, token=claim.token,
            code="internal_error", exit_confirmed=True, backend_confirmed=True,
        ) == "failed"
        db.commit()
    after = database_clock(engine)

    request, attempt = _artifact_rows(engine, claim)
    assert before <= attempt.finished_at <= request.finished_at <= after
    assert attempt.released_at == attempt.exit_confirmed_at == attempt.finished_at


def test_cancelled_materializations_stamp_the_database_clock(series_study, monkeypatch):
    engine = series_study.engine
    _queued_request(series_study)
    claim = _claim(engine)
    queued = _queued_request(series_study)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch, artifact_requests)
        _cancel(series_study, queued)
        _cancel(series_study, claim.request_id)
    after = database_clock(engine)

    with Session(engine) as db:
        unclaimed = db.get_one(ArtifactMaterializationRequest, queued)
    assert before <= unclaimed.cancel_requested_at == unclaimed.finished_at <= after
    request, attempt = _artifact_rows(engine, claim)
    assert before <= request.cancel_requested_at == attempt.cancel_requested_at <= after


def test_a_consumed_preview_is_claimed_and_finished_on_the_database_clock(
    previewable, monkeypatch, tmp_path
):
    engine = previewable.engine
    _admit(previewable)
    before = database_clock(engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        _consume(previewable, tmp_path)
    after = database_clock(engine)

    preview = _only_preview(engine)
    assert before <= preview.claimed_at <= preview.finished_at <= after
    assert preview.released_at == preview.finished_at


def test_a_cancelled_preview_stamps_the_database_clock(previewable, monkeypatch):
    engine = previewable.engine
    _admit(previewable)
    with Session(engine) as db:
        _claim_with_child(db)
        db.commit()
    preview = _only_preview(engine)
    before = database_clock(engine)
    with monkeypatch.context() as patch, Session(engine) as db:
        skewed_application_clock(patch)
        preview_service.cancel_preview(db, preview.id, preview.token)
        db.commit()
    after = database_clock(engine)

    with Session(engine) as db:
        cancelled = db.get_one(ScientificPreviewAttempt, preview.id)
    assert before <= cancelled.cancel_requested_at <= after
