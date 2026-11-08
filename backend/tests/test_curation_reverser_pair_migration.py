"""Revision reverser_pair_20261107_01 refuses, at commit, a reversed action with no reverser."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = [pytest.mark.integration, pytest.mark.core]

PREVIOUS_REVISION = "experiment_guard_20261107_01"
REVISION = "reverser_pair_20261107_01"

_INSERT_ACTION = text(
    "INSERT INTO curation_actions (workspace_id, action_type, status, actor, reversed_action_id) "
    "VALUES (:workspace, :action_type, 'applied', 'test', :reversed) RETURNING id"
)
_MARK_REVERSED = text("UPDATE curation_actions SET status = 'reversed' WHERE id = :id")
_RECORD_REVERSER = text(
    "UPDATE curation_actions SET reversed_by_action_id = :reverser WHERE id = :id"
)


def _action(connection, workspace, action_type="mark_invalid", reversed_action=None):
    return connection.execute(
        _INSERT_ACTION,
        {"workspace": workspace, "action_type": action_type, "reversed": reversed_action},
    ).scalar_one()


def _reverse(connection, workspace, action_id):
    connection.execute(_MARK_REVERSED, {"id": action_id})
    reverser = _action(connection, workspace, "reverse_action", action_id)
    connection.execute(_RECORD_REVERSER, {"id": action_id, "reverser": reverser})


def _pairs(engine):
    with engine.connect() as connection:
        return {
            row.id: (row.status, row.reversed_by_action_id is not None)
            for row in connection.execute(
                text("SELECT id, status, reversed_by_action_id FROM curation_actions")
            )
        }


def test_a_reversed_action_needs_its_reverser_by_commit(guarded_database):
    target = prepared_target(guarded_database, "reverser_pair", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            workspace = connection.execute(
                text("INSERT INTO workspaces (slug, name) VALUES ('pair', 'Pair') RETURNING id")
            ).scalar_one()
            reversed_action = _action(connection, workspace)
            _reverse(connection, workspace, reversed_action)
            applied = _action(connection, workspace)
            remap = _action(connection, workspace, "remap_metric")

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        before = _pairs(engine)
        assert before[reversed_action] == ("reversed", True)

        assert _refused(engine, _MARK_REVERSED.text, {"id": applied})[0] == "23514"
        orphaning = "DELETE FROM curation_actions WHERE reversed_action_id = :id"
        assert _refused(engine, orphaning, {"id": reversed_action})[0] == "23514"
        assert _pairs(engine) == before

        with engine.begin() as connection:
            _reverse(connection, workspace, remap)
        assert _pairs(engine)[remap] == ("reversed", True)

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.begin() as connection:
            connection.execute(_MARK_REVERSED, {"id": applied})
        assert _pairs(engine)[applied] == ("reversed", False)
    finally:
        engine.dispose()
