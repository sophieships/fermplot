"""Revision jobs_table_20261116_01 adds the jobs table and removes it again on downgrade."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "study_draft_scope_20261116_01"
JOBS_REVISION = "jobs_table_20261116_01"

_JOB = (
    "INSERT INTO jobs (workspace_id, kind, max_attempts, principal_id, principal_type, "
    "actor_name, credential_kind) SELECT id, 'probe', 1, uuid_generate_v4(), 'user', "
    "'tester', 'development' FROM workspaces ORDER BY slug LIMIT 1"
)


def test_the_jobs_table_arrives_guarded_and_leaves_with_its_rows(guarded_database):
    target = prepared_target(guarded_database, "jobs", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        upgrade = _alembic(target, "upgrade", JOBS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.begin() as connection:
            connection.execute(text(_JOB))
            connection.execute(text(_JOB))
            orders = (
                connection.execute(text("SELECT enqueue_order FROM jobs ORDER BY enqueue_order"))
                .scalars()
                .all()
            )
        assert orders[0] < orders[1]
        assert _refused(engine, "UPDATE jobs SET state = 'succeeded'")[0] == "23514"

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(text("SELECT to_regclass('jobs')")).scalar_one() is None
            assert (
                connection.execute(
                    text("SELECT to_regclass('jobs_enqueue_order_seq')")
                ).scalar_one()
                is None
            )
        again = _alembic(target, "upgrade", JOBS_REVISION)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM jobs")).scalar_one() == 0
    finally:
        engine.dispose()
