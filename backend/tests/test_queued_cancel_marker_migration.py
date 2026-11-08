"""Revision queued_cancel_20261108_01 refuses, and never corrects, a queued row with a cancel marker."""

import pytest
from sqlalchemy import text

from tests.artifact_fixtures import series_study as series_study
from tests.migration_fixtures import _alembic
from tests.response_fixtures import response_job_probe as response_job_probe
from tests.response_fixtures import responses as responses
from tests.test_attempt_stamps_clock import _queued_request
from tests.test_queued_cancel_marker import STRAND

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "terminal_guards_20261108_01"

_CANCEL = (
    "UPDATE {} SET state = 'cancelled', finished_at = now(),"
    " control_revision = control_revision + 1 WHERE id = :id"
)


def _queued_job(request):
    probe = request.getfixturevalue("response_job_probe")
    engine = request.getfixturevalue("responses")[1]
    with engine.begin() as connection:
        return engine, probe.insert(connection, "queued")


def _queued_materialization(request):
    study = request.getfixturevalue("series_study")
    return study.engine, _queued_request(study)


@pytest.mark.parametrize(
    ("queue", "table", "constraint"),
    [
        (_queued_job, "response_jobs", "chk_response_jobs_queued_uncancelled"),
        (
            _queued_materialization,
            "artifact_materialization_requests",
            "chk_artifact_requests_queued_uncancelled",
        ),
    ],
    ids=["response_job", "artifact_request"],
)
def test_a_stored_stranded_row_blocks_the_upgrade_until_it_is_finished(
    request, guarded_database, queue, table, constraint
):
    engine, row_id = queue(request)
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    with engine.begin() as connection:
        connection.execute(text(STRAND.format(table)), {"id": row_id})

    blocked = _alembic(guarded_database, "upgrade", "head")
    assert blocked.returncode != 0
    assert constraint in blocked.stderr

    with engine.begin() as connection:
        connection.execute(text(_CANCEL.format(table)), {"id": row_id})
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    with engine.connect() as connection:
        assert connection.execute(
            text(f"SELECT state FROM {table} WHERE id = :id"), {"id": row_id}
        ).scalar_one() == "cancelled"
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
