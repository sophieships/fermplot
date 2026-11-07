"""Revision corpus_limited_20261107_01 lets a ledger end ``limited`` and undoes it."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "reverser_pair_20261107_01"
REVISION = "corpus_limited_20261107_01"
STATUSES = ("pending", "running", "completed", "failed")


def _seed(connection):
    workspace_id = connection.execute(
        text("INSERT INTO workspaces (slug, name) VALUES ('ledger', 'Ledger') RETURNING id")
    ).scalar_one()
    return {
        status: connection.execute(
            text(
                "INSERT INTO corpus_loads (workspace_id, corpus_name, corpus_fingerprint, "
                "manifest_schema_version, generator_revision, expected_run_count, "
                "actor_label, status) "
                "VALUES (:workspace, :name, 'f', 1, 'g', 1, 'migration', :status) RETURNING id"
            ),
            {"workspace": workspace_id, "name": f"corpus-{status}", "status": status},
        ).scalar_one()
        for status in STATUSES
    }


def _statuses(engine):
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, status FROM corpus_loads"))
        return {row.id: row.status for row in rows}


def test_stored_ledgers_survive_and_limited_is_accepted_only_after_the_upgrade(guarded_database):
    target = prepared_target(guarded_database, "corpus_ledger_limited", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    limit = "UPDATE corpus_loads SET status = 'limited' WHERE id = :id"
    try:
        with engine.begin() as connection:
            ledgers = _seed(connection)
        stored = {ledger: status for status, ledger in ledgers.items()}
        assert _refused(engine, limit, {"id": ledgers["running"]})[0] == "23514"

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        assert _statuses(engine) == stored
        with engine.begin() as connection:
            connection.execute(text(limit), {"id": ledgers["running"]})

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
        assert _statuses(engine) == stored
        assert _refused(engine, limit, {"id": ledgers["running"]})[0] == "23514"
    finally:
        engine.dispose()
