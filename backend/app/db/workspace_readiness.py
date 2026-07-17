"""Validate the application database before workspace enforcement starts."""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import Connection, text

from app.db.database import engine

EXPECTED_REVISION = "0010_enforce_workspace_ownership"
DIRECT_OWNER_TABLES = frozenset(
    {
        "analysis_runs",
        "curation_actions",
        "data_sources",
        "experiments",
        "measurements",
        "runs",
        "uploaded_files",
    }
)
REQUIRED_TRIGGER_BINDINGS = frozenset(
    {
        (
            "public",
            "analysis_runs",
            "trg_analysis_runs_input_workspace",
            "fermplot_check_analysis_inputs",
        ),
        (
            "public",
            "derived_metrics",
            "trg_derived_metrics_input_workspace",
            "fermplot_check_derived_metric_inputs",
        ),
        (
            "public",
            "derived_metrics",
            "trg_derived_metrics_workspace",
            "fermplot_check_derived_metric_workspace",
        ),
        (
            "public",
            "audit_logs",
            "trg_audit_log_hash_chain",
            "audit_log_hash_chain",
        ),
    }
)
REQUIRED_AUDIT_FUNCTIONS = frozenset(
    {
        "audit_log_compute_hash",
        "audit_log_compute_hash_v2",
    }
)


class WorkspaceReadinessError(RuntimeError):
    """Raised when the runtime database lacks the final workspace boundary."""


def assert_workspace_schema_ready(connection: Connection) -> None:
    """Fail unless the connected application database has the final boundary."""
    revisions = set(
        connection.execute(text("SELECT version_num FROM alembic_version")).scalars()
    )
    if revisions != {EXPECTED_REVISION}:
        raise WorkspaceReadinessError(
            f"Application database is not at {EXPECTED_REVISION}: "
            f"{sorted(revisions) or ['unversioned']}"
        )

    owner_columns = _rows_by_name(
        connection.execute(
            text(
                """
                SELECT table_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND column_name = 'workspace_id'
                  AND table_name = ANY(:table_names)
                """
            ),
            {"table_names": sorted(DIRECT_OWNER_TABLES)},
        ).all()
    )
    expected_columns = {table_name: "NO" for table_name in DIRECT_OWNER_TABLES}
    if owner_columns != expected_columns:
        raise WorkspaceReadinessError(
            "Application database has incomplete workspace ownership columns"
        )

    trigger_bindings = set(
        connection.execute(
            text(
                """
                SELECT
                    namespace.nspname,
                    relation.relname,
                    trigger.tgname,
                    function.proname
                FROM pg_trigger AS trigger
                JOIN pg_class AS relation
                  ON relation.oid = trigger.tgrelid
                JOIN pg_namespace AS namespace
                  ON namespace.oid = relation.relnamespace
                JOIN pg_proc AS function
                  ON function.oid = trigger.tgfoid
                WHERE NOT trigger.tgisinternal
                  AND trigger.tgname = ANY(:trigger_names)
                """
            ),
            {
                "trigger_names": sorted(
                    binding[2] for binding in REQUIRED_TRIGGER_BINDINGS
                )
            },
        ).all()
    )
    if not REQUIRED_TRIGGER_BINDINGS.issubset(trigger_bindings):
        raise WorkspaceReadinessError(
            "Application database has incomplete workspace trigger bindings"
        )

    audit_functions = set(
        connection.execute(
            text(
                """
                SELECT procedure.proname
                FROM pg_proc AS procedure
                JOIN pg_namespace AS namespace
                  ON namespace.oid = procedure.pronamespace
                WHERE namespace.nspname = 'public'
                  AND procedure.proname = ANY(:function_names)
                """
            ),
            {"function_names": sorted(REQUIRED_AUDIT_FUNCTIONS)},
        ).scalars()
    )
    if audit_functions != REQUIRED_AUDIT_FUNCTIONS:
        raise WorkspaceReadinessError(
            "Application database has incomplete audit hash functions"
        )

    audit_columns = _rows_by_name(
        connection.execute(
            text(
                """
                SELECT column_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'audit_logs'
                  AND column_name IN ('workspace_id', 'hash_version')
                """
            )
        ).all()
    )
    if audit_columns != {"workspace_id": "YES", "hash_version": "NO"}:
        raise WorkspaceReadinessError(
            "Application database has incomplete workspace audit columns"
        )


def _rows_by_name(rows: list[tuple[str, str]]) -> Mapping[str, str]:
    return {name: value for name, value in rows}


def main() -> None:
    """Validate the database selected by the runtime DATABASE_URL."""
    with engine.connect() as connection:
        assert_workspace_schema_ready(connection)
    print(f"Workspace enforcement schema ready at {EXPECTED_REVISION}")


if __name__ == "__main__":
    main()
