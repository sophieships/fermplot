"""Revision response_count_20261107_01 keeps stored jobs and pins the count outside a claim."""

import pytest
from sqlalchemy import text

from app.db.database import engine
from tests.migration_fixtures import _alembic, _refused
from tests.response_fixtures import response_job_probe as response_job_probe
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "recompute_live_20261107_01"

_REQUEUE = (
    "UPDATE response_jobs SET state = 'queued', attempt_count = attempt_count + 1, "
    "control_revision = control_revision + 1 WHERE id = :id"
)


def _jobs():
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT to_jsonb(j) FROM response_jobs j ORDER BY id")
        ).scalars().all()


def test_downgrade_lets_a_requeue_raise_the_count_and_the_upgrade_keeps_that_row(
    guarded_database, response_job_probe
):
    with engine.begin() as connection:
        running = response_job_probe.insert(connection, "running")
        response_job_probe.insert(connection, "queued")
    stored = _jobs()
    assert _refused(engine, _REQUEUE, {"id": running})[0] == "23514"

    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    assert _jobs() == stored
    with engine.begin() as connection:
        connection.execute(text(_REQUEUE), {"id": running})
    raised = _jobs()

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert _jobs() == raised
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
