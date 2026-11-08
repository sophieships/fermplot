"""Revision response_count_20261107_01 keeps stored jobs and pins the count outside a claim."""

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.db.database import engine
from app.models.domain import ResponseJob
from tests.migration_fixtures import _alembic
from tests.response_fixtures import downgrade_keeping_response_jobs, stored_response_jobs
from tests.response_fixtures import response_job_probe as response_job_probe
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "recompute_live_20261107_01"


def _requeue_raising_the_count(job_id):
    with engine.begin() as connection:
        connection.execute(
            update(ResponseJob)
            .where(ResponseJob.id == job_id)
            .values(
                state="queued",
                attempt_count=ResponseJob.attempt_count + 1,
                control_revision=ResponseJob.control_revision + 1,
            )
        )


def test_downgrade_lets_a_requeue_raise_the_count_and_the_upgrade_keeps_that_row(
    guarded_database, response_job_probe
):
    with engine.begin() as connection:
        running = response_job_probe.insert(connection, "running")
        response_job_probe.insert(connection, "queued")
    with pytest.raises(IntegrityError, match="invalid response job transition running -> queued"):
        _requeue_raising_the_count(running)

    downgrade_keeping_response_jobs(guarded_database, PREVIOUS_REVISION)
    _requeue_raising_the_count(running)
    raised = stored_response_jobs()

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert stored_response_jobs() == raised
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
