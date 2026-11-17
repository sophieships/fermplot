"""Contained attempts take their claim instant and deadlines from the database clock."""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Job, ResponseJobAttempt
from app.workers.artifact_control import ARTIFACT_KIND
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    claim_materialization,
)
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import (
    _claim,
    _queued_jobs,
    database_clock,
    skewed_application_clock,
)
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

BOUNDS = dict(lease_seconds=60, sql_deadline_seconds=120, wall_deadline_seconds=180)


def _assert_on_database_clock(attempt, before, after):
    assert before <= attempt.claimed_at <= after
    assert attempt.lease_expires_at - attempt.claimed_at == timedelta(seconds=60)
    assert attempt.sql_deadline_at - attempt.claimed_at == timedelta(seconds=120)
    assert attempt.wall_deadline_at - attempt.claimed_at == timedelta(seconds=180)


def test_a_response_claim_ignores_a_skewed_application_clock(responses, monkeypatch):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    before = database_clock(engine)
    with monkeypatch.context() as patch, Session(engine) as db:
        skewed_application_clock(patch)
        claimed = _claim(db, **BOUNDS)
    after = database_clock(engine)

    with Session(engine) as db:
        attempt = db.get_one(ResponseJobAttempt, claimed.attempt_id)
    _assert_on_database_clock(attempt, before, after)
    assert claimed.claimed_at == attempt.claimed_at == attempt.heartbeat_at


def test_an_artifact_claim_ignores_a_skewed_application_clock(series_study, monkeypatch):
    engine = series_study.engine
    _async_refresh(series_study, _created_artifact(series_study, _timeseries_spec(series_study)))
    before = database_clock(engine)
    bounded = replace(ARTIFACT_KIND, policy=replace(ARTIFACT_KIND.policy, **BOUNDS))
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        claim = claim_materialization(engine, bounded)
    after = database_clock(engine)

    with Session(engine) as db:
        job = db.get_one(Job, claim.job_id)
    _assert_on_database_clock(job, before, after)
