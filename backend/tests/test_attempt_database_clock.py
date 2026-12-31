"""A job claim takes its claim instant and deadlines from the database clock."""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Job
from app.workers.artifact_control import ARTIFACT_KIND
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
    claim_materialization,
)
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import database_clock, skewed_application_clock

pytestmark = [pytest.mark.integration, pytest.mark.cold_start]

BOUNDS = dict(lease_seconds=60, sql_deadline_seconds=120, wall_deadline_seconds=180)


def _assert_on_database_clock(job, before, after):
    assert before <= job.claimed_at <= after
    assert job.lease_expires_at - job.claimed_at == timedelta(seconds=60)
    assert job.sql_deadline_at - job.claimed_at == timedelta(seconds=120)
    assert job.wall_deadline_at - job.claimed_at == timedelta(seconds=180)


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
    assert claim.claimed_at == job.claimed_at
