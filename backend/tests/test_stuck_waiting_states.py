"""The stuck-state report lists every waiting state past its deadline or without its owner."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db import stuck_states
from app.services.scientific_admission import admit_preparation
from app.workers import job_backends, job_queue
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    claim_materialization,
    release_materialization,
)
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import _backdate_admissions
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.integration, pytest.mark.cold_start]

HOUR_AGO = timedelta(hours=1)


def _stuck(database_url, machine):
    report = stuck_states.stuck_states(database_url)
    return [row for row in report["rows"] if row["machine"] == machine]


def test_a_preparation_admission_the_sweep_left_past_its_expiry_is_listed(
    responses, guarded_database
):
    _client, engine, actor, _catalogue = responses
    workspace_id = actor.active_workspace.id
    with Session(engine) as db:
        stale = admit_preparation(
            db, workspace_id=workspace_id, principal_id=uuid4(), ttl_seconds=10
        ).id
        admit_preparation(db, workspace_id=workspace_id, principal_id=uuid4(), ttl_seconds=10)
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
    artifact_ids = [
        _created_artifact(series_study, _timeseries_spec(series_study)) for _ in range(3)
    ]
    for artifact_id in artifact_ids:
        assert _async_refresh(series_study, artifact_id).status_code == 202
    lapsed, ended = claim_materialization(engine), claim_materialization(engine)
    backdate_row("jobs", lapsed.job_id, HOUR_AGO, "claimed_at", "lease_expires_at")
    with engine.connect() as held:
        assert job_queue.transact(
            engine, lambda db: job_backends.register_backend(db, ended, held, "stuck-backend")
        )
        assert (
            release_materialization(engine, ended, "internal_error", backend_confirmed=False)
            == "failed"
        )
        backdate_row("jobs", ended.job_id, HOUR_AGO, "finished_at")

        jobs = _stuck(guarded_database.database_url, "job")

    assert [
        (row["job_id"], row["state"], row["stuck"], row["backend_registered"]) for row in jobs
    ] == [
        (str(lapsed.job_id), "running", "past_deadline", False),
        (str(ended.job_id), "failed", "past_deadline", True),
    ]
