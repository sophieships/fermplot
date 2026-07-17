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
REQUIRED_TRIGGERS = frozenset(
    {
        "trg_analysis_runs_input_workspace",
        "trg_derived_metrics_input_workspace",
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

    triggers = set(
        connection.execute(
            text(
                """
                SELECT tgname
                FROM pg_trigger
                WHERE NOT tgisinternal
                  AND tgname = ANY(:trigger_names)
                """
            ),
            {"trigger_names": sorted(REQUIRED_TRIGGERS)},
        ).scalars()
    )
    if triggers != REQUIRED_TRIGGERS:
        raise WorkspaceReadinessError(
            "Application database has incomplete analysis lineage triggers"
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
