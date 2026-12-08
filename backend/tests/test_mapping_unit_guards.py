"""Database enforcement of metric mapping unit resolution."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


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


def _insert(connection, source_id, column, state, unit_id, *, origin=None):
    connection.execute(
        text(
            "INSERT INTO metric_mappings (data_source_id, column_name, unit_id, "
            "unit_resolution, unit_origin, resolution_method) "
            "VALUES (:source_id, :column, :unit_id, :state, :origin, 'exact')"
        ),
        {
            "source_id": source_id,
            "column": column,
            "unit_id": unit_id,
            "state": state,
            "origin": origin,
        },
    )


@pytest.mark.parametrize(
    "state, has_unit",
    [
        ("resolved", True),
        ("absent_default", True),
        ("absent", False),
        ("explicit_unresolved", False),
    ],
)
def test_only_resolved_or_defaulted_mappings_have_a_unit(migrated_engine, state, has_unit):
    with migrated_engine.begin() as connection:
        source, unit = _source_and_unit(connection)
        _insert(
            connection,
            source,
            "Valid",
            state,
            unit if has_unit else None,
            origin="header" if has_unit else None,
        )
    with pytest.raises(IntegrityError, match="chk_metric_mappings_unit_resolution_unit"):
        with migrated_engine.begin() as connection:
            _insert(
                connection,
                source,
                "Mismatch",
                state,
                None if has_unit else unit,
                origin=None if has_unit else "header",
            )


def test_a_unit_bearing_mapping_requires_an_origin(migrated_engine):
    with migrated_engine.begin() as connection:
        source, unit = _source_and_unit(connection)
    with pytest.raises(IntegrityError, match="chk_metric_mappings_unit_origin_unit"):
        with migrated_engine.begin() as connection:
            _insert(connection, source, "No origin", "resolved", unit)
