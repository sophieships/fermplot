"""Revision response_failure_20261107_01 keeps stored jobs and closes codes and moves."""

import pytest
from sqlalchemy import text

from app.db.database import engine
from tests.migration_fixtures import _alembic, _refused
from tests.response_fixtures import response_job_probe as response_job_probe
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "artifact_attempt_20261107_01"

_FAIL = (
    "UPDATE response_jobs SET state = 'failed', failure_code = :code, finished_at = now(), "
    "control_revision = control_revision + 1 WHERE id = :id"
)


def _jobs():
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT to_jsonb(j) FROM response_jobs j ORDER BY id")
        ).scalars().all()


def test_downgrade_reopens_queued_to_failed_and_an_undeclared_code_blocks_the_upgrade(
    guarded_database, response_job_probe
):
    with engine.begin() as connection:
        queued = response_job_probe.insert(connection, "queued")
        running = response_job_probe.insert(connection, "running")
        response_job_probe.insert(connection, "failed")
    stored = _jobs()
    assert _refused(engine, _FAIL, {"id": queued, "code": "internal_error"})[0] == "23514"

    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    assert _jobs() == stored
    with engine.begin() as connection:
        connection.execute(text(_FAIL), {"id": queued, "code": "internal_error"})
        connection.execute(text(_FAIL), {"id": running, "code": "cap_not_applied"})

    blocked = _alembic(guarded_database, "upgrade", "head")
    assert blocked.returncode != 0
    assert "chk_response_jobs_failure_code" in blocked.stderr

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM response_jobs WHERE id = :id"), {"id": running})
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
