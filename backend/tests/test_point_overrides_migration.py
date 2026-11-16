"""Revision point_overrides_20261116_01 adds point overrides and two channel columns."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "layout_fingerprints_20261115_01"
OVERRIDES_REVISION = "point_overrides_20261116_01"

_WORKSPACE = "INSERT INTO workspaces (id, slug, name) VALUES (:workspace, :slug, 'Overrides')"
_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "VALUES (:run, :workspace, 'curated', 'completed')"
)
_SOURCE = (
    "INSERT INTO data_sources (id, workspace_id, run_id, source_type, source_kind) "
    "VALUES (:source, :workspace, :run, 'csv_upload', 'timeseries')"
)
_MAPPING = (
    "INSERT INTO metric_mappings (id, data_source_id, column_name, resolution_method) "
    "VALUES (:mapping, :source, 'OD 600', 'manual')"
)
_ACTION = (
    "INSERT INTO curation_actions (id, workspace_id, action_type, actor) "
    "VALUES (:action, :workspace, 'mark_invalid', 'curator')"
)
_OVERRIDE = (
    "INSERT INTO measurement_point_overrides "
    "(curation_action_id, workspace_id, data_source_id, column_name, row_index, quality) "
    "VALUES (:action, :workspace, :source, 'OD 600', 4, 'bad')"
)


def _owned(connection, slug: str) -> dict:
    ids = {name: uuid4() for name in ("workspace", "run", "source", "mapping", "action")}
    for statement in (_WORKSPACE, _RUN, _SOURCE, _MAPPING, _ACTION):
        connection.execute(text(statement), {**ids, "slug": slug})
    return ids


def _overrides(engine) -> list:
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT curation_action_id, data_source_id, column_name, row_index, quality, "
                "value FROM measurement_point_overrides"
            )
        ).all()


def _channel_columns(engine) -> set[str]:
    return {column["name"] for column in inspect(engine).get_columns("measurement_channels")}


def test_overrides_keep_one_workspace_and_the_downgrade_drops_what_the_upgrade_added(
    guarded_database,
):
    target = prepared_target(guarded_database, "point_overrides", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    added = {"metric_mapping_id", "source_value"}
    try:
        with engine.begin() as connection:
            home, foreign = _owned(connection, "overrides-a"), _owned(connection, "overrides-b")

        upgrade = _alembic(target, "upgrade", OVERRIDES_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert added <= _channel_columns(engine)

        with engine.begin() as connection:
            connection.execute(text(_OVERRIDE), home)
        assert _refused(engine, _OVERRIDE, {**home, "source": foreign["source"]}) == (
            "23503",
            "measurement_point_overrides_data_source_id_fkey",
        )
        assert _refused(engine, _OVERRIDE, {**home, "action": foreign["action"]}) == (
            "23503",
            "measurement_point_overrides_curation_action_id_fkey",
        )
        assert _overrides(engine) == [(home["action"], home["source"], "OD 600", 4, "bad", None)]

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert not inspect(engine).has_table("measurement_point_overrides")
        assert not added & _channel_columns(engine)

        again = _alembic(target, "upgrade", OVERRIDES_REVISION)
        assert again.returncode == 0, again.stderr
        assert _overrides(engine) == []
        with engine.begin() as connection:
            connection.execute(text(_OVERRIDE), home)
            connection.execute(text("DELETE FROM curation_actions WHERE id = :action"), home)
        assert _overrides(engine) == []
    finally:
        engine.dispose()
