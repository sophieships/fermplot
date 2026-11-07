"""Revision mapping_unit_check_20261107_01 keeps every valid mapping and refuses a mismatch."""

from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests import migration_fixtures

pytestmark = pytest.mark.integration

CHECK_REVISION = "mapping_unit_check_20261107_01"
PREVIOUS_REVISION = "access_pending_20261107_01"
VALID = {
    "resolved": True,
    "absent_default": True,
    "absent": False,
    "explicit_unresolved": False,
}


@contextmanager
def _previous_schema(guarded_database, suffix: str):
    target = migration_fixtures.prepared_target(guarded_database, suffix, PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        yield target, engine
    finally:
        engine.dispose()


def _source_and_unit(connection):
    workspace_id = connection.execute(
        text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
    ).scalar_one()
    run_id = connection.execute(
        text(
            "INSERT INTO runs (workspace_id, name, status) "
            "VALUES (:workspace_id, 'Mapping unit run', 'completed') RETURNING id"
        ),
        {"workspace_id": workspace_id},
    ).scalar_one()
    source_id = connection.execute(
        text(
            "INSERT INTO data_sources (workspace_id, run_id, source_type, source_name) "
            "VALUES (:workspace_id, :run_id, 'csv_upload', 'mapping.csv') RETURNING id"
        ),
        {"workspace_id": workspace_id, "run_id": run_id},
    ).scalar_one()
    unit_id = connection.execute(text("SELECT id FROM units ORDER BY symbol LIMIT 1")).scalar_one()
    return source_id, unit_id


def _insert(connection, source_id, column, state, unit_id):
    connection.execute(
        text(
            "INSERT INTO metric_mappings (data_source_id, column_name, unit_id, "
            "unit_resolution, resolution_method) "
            "VALUES (:source_id, :column, :unit_id, :state, 'exact')"
        ),
        {"source_id": source_id, "column": column, "unit_id": unit_id, "state": state},
    )


def _mappings(connection, source_id):
    return sorted(
        tuple(row)
        for row in connection.execute(
            text(
                "SELECT column_name, unit_resolution, unit_id FROM metric_mappings "
                "WHERE data_source_id = :source_id"
            ),
            {"source_id": source_id},
        )
    )


def test_valid_mappings_survive_and_a_mismatch_is_refused(guarded_database):
    with _previous_schema(guarded_database, "mapping_unit") as (target, engine):
        with engine.begin() as connection:
            source_id, unit_id = _source_and_unit(connection)
            for state, with_unit in VALID.items():
                _insert(connection, source_id, state, state, unit_id if with_unit else None)
            before = _mappings(connection, source_id)

        upgraded = migration_fixtures._alembic(target, "upgrade", CHECK_REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        with engine.connect() as connection:
            assert _mappings(connection, source_id) == before
        for state, with_unit in VALID.items():
            mismatched = None if with_unit else unit_id
            with pytest.raises(IntegrityError), engine.begin() as connection:
                _insert(connection, source_id, f"bad {state}", state, mismatched)

        assert migration_fixtures._alembic(target, "downgrade", PREVIOUS_REVISION).returncode == 0


def test_a_resolved_mapping_without_a_unit_blocks_the_upgrade(guarded_database):
    with _previous_schema(guarded_database, "mapping_unit_bad") as (target, engine):
        with engine.begin() as connection:
            source_id, _ = _source_and_unit(connection)
            _insert(connection, source_id, "Glucose", "resolved", None)

        upgraded = migration_fixtures._alembic(target, "upgrade", CHECK_REVISION)

        assert upgraded.returncode != 0
        assert "chk_metric_mappings_unit_resolution_unit" in upgraded.stderr
