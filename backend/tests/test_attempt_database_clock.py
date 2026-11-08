"""Contained attempts take their claim instant and deadlines from the database clock."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.models.domain import ArtifactMaterializationAttempt, ResponseJobAttempt
from app.workers import artifact_control, response_control
from app.workers.artifact_control import claim_next_request
from tests.artifact_fixtures import HOST as ARTIFACT_HOST
from tests.artifact_fixtures import _async_refresh, _created_artifact, _timeseries_spec
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import _claim, _queued_jobs
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

SKEW = timedelta(hours=1)
BOUNDS = dict(lease_seconds=60, sql_deadline_seconds=120, wall_deadline_seconds=180)


def _skewed():
    return utc_now() + SKEW


def _database_clock(engine):
    with Session(engine) as db:
        return db.scalar(select(func.clock_timestamp()))


def _assert_on_database_clock(attempt, before, after):
    assert before <= attempt.claimed_at <= after
    assert attempt.heartbeat_at == attempt.claimed_at
    assert attempt.lease_expires_at - attempt.claimed_at == timedelta(seconds=60)
    assert attempt.sql_deadline_at - attempt.claimed_at == timedelta(seconds=120)
    assert attempt.wall_deadline_at - attempt.claimed_at == timedelta(seconds=180)


def test_a_response_claim_ignores_a_skewed_application_clock(responses, monkeypatch):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    before = _database_clock(engine)
    with monkeypatch.context() as patch, Session(engine) as db:
        patch.setattr(response_control, "utc_now", _skewed)
        claimed = _claim(db, **BOUNDS)
    after = _database_clock(engine)

    with Session(engine) as db:
        attempt = db.get_one(ResponseJobAttempt, claimed.attempt_id)
    _assert_on_database_clock(attempt, before, after)
    assert claimed.claimed_at == attempt.claimed_at


def test_an_artifact_claim_ignores_a_skewed_application_clock(series_study, monkeypatch):
    engine = series_study.engine
    _async_refresh(series_study, _created_artifact(series_study, _timeseries_spec(series_study)))
    before = _database_clock(engine)
    with monkeypatch.context() as patch, Session(engine) as db:
        patch.setattr(artifact_control, "utc_now", _skewed)
        claim = claim_next_request(
            db, host=ARTIFACT_HOST, supervisor_pid=4243, supervisor_start_ticks=7, **BOUNDS
        )
    after = _database_clock(engine)

    with Session(engine) as db:
        attempt = db.get_one(ArtifactMaterializationAttempt, claim.attempt_id)
    _assert_on_database_clock(attempt, before, after)
