"""Database enforcement of workspace ownership for point overrides."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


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


def test_point_overrides_share_the_workspace_of_their_source_and_action(migrated_engine):
    engine = migrated_engine
    with engine.begin() as connection:
        home, foreign = _owned(connection, "overrides-a"), _owned(connection, "overrides-b")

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
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM curation_actions WHERE id = :action"), home)
    assert _overrides(engine) == []
