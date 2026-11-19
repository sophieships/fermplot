"""The stuck-state report lists every waiting state past its deadline or without its owner."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import stuck_states
from app.models.domain import ScientificPreviewAttempt
from app.services.scientific_admission import admit_preparation
from app.workers import job_queue
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    claim_materialization,
    release_materialization,
)
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import _admit, _backdate_admissions, _claim_with_backend
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

HOUR_AGO = timedelta(hours=1)


def _stuck(database_url, machine):
    report = stuck_states.stuck_states(database_url)
    return [row for row in report["rows"] if row["machine"] == machine]


def test_a_claimed_preview_past_its_deadline_with_a_backend_is_listed(
    previewable, guarded_database, backdate_row
):
    _admit(previewable)
    with Session(previewable.engine) as db:
        _claim_with_backend(db)
        db.commit()
        preview_id = db.scalars(select(ScientificPreviewAttempt.id)).one()
    backdate_row(
        "scientific_preview_attempts", preview_id, HOUR_AGO,
        "created_at", "claimed_at", "deadline_at",
    )

    attempts = _stuck(guarded_database.database_url, "contained_attempt")

    assert [
        (row["attempt_id"], row["family"], row["stuck"], row["backend_registered"])
        for row in attempts
    ] == [(str(preview_id), "preview", "past_deadline", True)]


def test_a_preparation_admission_the_sweep_left_past_its_expiry_is_listed(
    responses, guarded_database
):
    _client, engine, actor, _catalogue = responses
    workspace_id = actor.active_workspace.id
    with Session(engine) as db:
        stale = admit_preparation(
            db, workspace_id=workspace_id, principal_id=uuid4(), ttl_seconds=10
        ).id
        admit_preparation(
            db, workspace_id=workspace_id, principal_id=uuid4(), ttl_seconds=10
        )
        _backdate_admissions(db, HOUR_AGO, [stale])
        db.commit()

    admissions = _stuck(guarded_database.database_url, "preparation_admission")

    assert [(row["admission_id"], row["stuck"]) for row in admissions] == [
        (str(stale), "past_deadline")
    ]


def test_a_job_past_its_lease_and_an_ended_job_with_a_backend_are_listed(
    series_study, guarded_database, backdate_row
):
    engine = series_study.engine
    for _ in range(3):
        artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
        assert _async_refresh(series_study, artifact_id).status_code == 202
    lapsed, ended = claim_materialization(engine), claim_materialization(engine)
    backdate_row("jobs", lapsed.job_id, HOUR_AGO, "claimed_at", "lease_expires_at")
    with engine.connect() as held:
        assert job_queue.transact(
            engine, lambda db: job_queue.register_backend(db, ended, held, "stuck-backend")
        )
        assert release_materialization(
            engine, ended, "internal_error", backend_confirmed=False
        ) == "failed"
        backdate_row("jobs", ended.job_id, HOUR_AGO, "finished_at")

        jobs = _stuck(guarded_database.database_url, "job")

    assert [(row["job_id"], row["state"], row["stuck"], row["backend_registered"]) for row in jobs] == [
        (str(lapsed.job_id), "running", "past_deadline", False),
        (str(ended.job_id), "failed", "past_deadline", True),
    ]
