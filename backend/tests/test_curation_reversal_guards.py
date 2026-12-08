"""Database enforcement of curation reversal pairing at commit."""

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = [pytest.mark.integration, pytest.mark.core]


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


def test_a_reversed_action_needs_its_reverser_by_commit(migrated_engine):
    engine = migrated_engine
    with engine.begin() as connection:
        workspace = connection.execute(
            text("INSERT INTO workspaces (slug, name) VALUES ('pair', 'Pair') RETURNING id")
        ).scalar_one()
        reversed_action = _action(connection, workspace)
        _reverse(connection, workspace, reversed_action)
        applied = _action(connection, workspace)
        remap = _action(connection, workspace, "remap_metric")

    before = _pairs(engine)
    assert before[reversed_action] == ("reversed", True)

    assert _refused(engine, _MARK_REVERSED.text, {"id": applied})[0] == "23514"
    orphaning = "DELETE FROM curation_actions WHERE reversed_action_id = :id"
    assert _refused(engine, orphaning, {"id": reversed_action})[0] == "23514"
    assert _pairs(engine) == before

    with engine.begin() as connection:
        _reverse(connection, workspace, remap)
    assert _pairs(engine)[remap] == ("reversed", True)
