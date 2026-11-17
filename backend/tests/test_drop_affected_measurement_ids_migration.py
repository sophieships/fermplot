"""Revision drop_affected_ids_20261116_01 drops the row ids a curation action held."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "drop_legacy_analysis_20261116_01"
REVISION = "drop_affected_ids_20261116_01"

_ROW_ID = "00000000-0000-0000-0000-000000000001"
_ACTIONS = text("SELECT to_jsonb(action) FROM curation_actions AS action")


def test_upgrade_keeps_the_action_and_drops_its_row_ids(guarded_database):
    target = prepared_target(guarded_database, "drop_affected_ids", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            workspace = connection.execute(
                text("INSERT INTO workspaces (slug, name) VALUES ('ids', 'Ids') RETURNING id")
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO curation_actions "
                    "(workspace_id, action_type, actor, reason, affected_measurement_ids) "
                    "VALUES (:workspace, 'mark_invalid', 'test', 'Probe fault', "
                    "jsonb_build_array(CAST(:row_id AS text)))"
                ),
                {"workspace": workspace, "row_id": _ROW_ID},
            )
            before = connection.execute(_ACTIONS).scalar_one()

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            after = connection.execute(_ACTIONS).scalar_one()
        assert before.pop("affected_measurement_ids") == [_ROW_ID]
        assert after == before

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as connection:
            restored = connection.execute(_ACTIONS).scalar_one()
        assert restored == {**before, "affected_measurement_ids": None}
    finally:
        engine.dispose()
