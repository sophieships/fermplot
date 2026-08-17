"""Temporary proof that the rolling schema matches the accumulated migration head."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import Connection, create_engine, inspect, text

from app.db.current_schema import create_current_schema
from app.db.test_database import reset_test_database
from app.db.workspace_readiness import assert_workspace_schema_ready

_IGNORED_TRANSITION_TABLES = {
    "alembic_version",
    "corpus_metric_activation_changes",
    "ingestion_workspace_snapshot_repairs",
}


def _normalize(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def _inspector_snapshot(connection: Connection) -> dict[str, object]:
    inspector = inspect(connection)
    tables = sorted(set(inspector.get_table_names()) - _IGNORED_TRANSITION_TABLES)
    return {
        "tables": tables,
        "columns": {
            table: sorted(
                (
                    column["name"],
                    str(column["type"]),
                    column["nullable"],
                    str(column["default"]),
                )
                for column in inspector.get_columns(table)
            )
            for table in tables
        },
        "primary_keys": {
            table: inspector.get_pk_constraint(table)["constrained_columns"]
            for table in tables
        },
        "constraints": sorted(
            connection.execute(
                text(
                    """
                    SELECT relation.relname, con.conname,
                           con.contype::text,
                           con.condeferrable, con.condeferred,
                           con.confdeltype::text
                    FROM pg_constraint AS con
                    JOIN pg_class AS relation ON relation.oid = con.conrelid
                    JOIN pg_namespace AS namespace
                      ON namespace.oid = relation.relnamespace
                    WHERE namespace.nspname = 'public'
                      AND relation.relname <> ALL(:ignored)
                    """
                ),
                {"ignored": sorted(_IGNORED_TRANSITION_TABLES)},
            ).all()
        ),
        "indexes": sorted(
            (table, index["name"], tuple(index["column_names"]))
            for table in tables
            for index in inspector.get_indexes(table)
        ),
    }


def _postgres_snapshot(connection: Connection) -> dict[str, object]:
    functions = connection.execute(
        text(
            """
            SELECT procedure.proname,
                   pg_get_function_identity_arguments(procedure.oid),
                   pg_get_functiondef(procedure.oid)
            FROM pg_proc AS procedure
            JOIN pg_namespace AS namespace
              ON namespace.oid = procedure.pronamespace
            WHERE namespace.nspname = 'public'
              AND (procedure.proname LIKE 'fermplot_%'
                   OR procedure.proname LIKE 'audit_log%')
            ORDER BY 1, 2
            """
        )
    ).all()
    triggers = connection.execute(
        text(
            """
            SELECT relation.relname, trigger.tgname,
                   trigger.tgenabled, function.proname,
                   pg_get_triggerdef(trigger.oid, true)
            FROM pg_trigger AS trigger
            JOIN pg_class AS relation ON relation.oid = trigger.tgrelid
            JOIN pg_proc AS function ON function.oid = trigger.tgfoid
            JOIN pg_namespace AS namespace
              ON namespace.oid = relation.relnamespace
            WHERE namespace.nspname = 'public' AND NOT trigger.tgisinternal
            ORDER BY 1, 2
            """
        )
    ).all()
    return {
        "functions": [(name, args, _normalize(body)) for name, args, body in functions],
        "triggers": [
            (table, name, enabled, function, _normalize(definition))
            for table, name, enabled, function, definition in triggers
        ],
        "roles": connection.execute(text("SELECT name FROM roles ORDER BY name")).all(),
        "units": connection.execute(text("SELECT symbol FROM units ORDER BY symbol")).all(),
        "timezone": connection.execute(
            text("SELECT key, value FROM system_settings ORDER BY key")
        ).all(),
    }


@pytest.mark.integration
def test_current_schema_matches_legacy_migration_head(guarded_database):
    """Compare a fresh canonical build with the last pre-squash migration head."""
    current = guarded_database.for_sibling_database("fermplot_test_current")
    reset_test_database(current)
    current_engine = create_engine(current.migration_database_url)
    legacy_engine = create_engine(guarded_database.migration_database_url)
    try:
        with current_engine.begin() as connection:
            create_current_schema(connection)
            connection.exec_driver_sql(
                "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"
            )
            connection.exec_driver_sql(
                "INSERT INTO alembic_version VALUES ('0014_cell_culture_units')"
            )

        with legacy_engine.connect() as legacy, current_engine.connect() as fresh:
            assert _inspector_snapshot(fresh) == _inspector_snapshot(legacy)
            assert _postgres_snapshot(fresh) == _postgres_snapshot(legacy)
            assert_workspace_schema_ready(fresh)
    finally:
        legacy_engine.dispose()
        current_engine.dispose()
