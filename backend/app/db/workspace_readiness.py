"""Validate the application database before workspace enforcement starts."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

from app.db.database import engine

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _current_schema_revision() -> str:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    head = ScriptDirectory.from_config(config).get_current_head()
    if head is None:
        raise RuntimeError("Alembic has no current schema head")
    return head


REQUIRED_REVISION = _current_schema_revision()
DIRECT_OWNER_TABLES = frozenset(
    {
        "analysis_runs",
        "command_receipts",
        "command_receipt_experiments",
        "condition_assignments",
        "curation_actions",
        "curation_replay_outcomes",
        "data_sources",
        "experiment_analysis_plan_factor_codings",
        "experiment_analysis_plan_interactions",
        "experiment_analysis_plan_revisions",
        "experiment_changes",
        "experiment_completion_snapshots",
        "experiment_confirmations",
        "ingestion_upload_destinations",
        "experiment_design_units",
        "experiment_reference_runs",
        "experiment_unit_bindings",
        "experiments",
        "factor_definition_versions",
        "factor_definitions",
        "measurement_channels",
        "removed_source_rows",
        "measurement_point_overrides",
        "notes",
        "reference_members",
        "reference_sets",
        "run_templates",
        "runs",
        "seed_links",
        "uploaded_files",
        "vessels",
        "scientific_storage_budgets",
        "scientific_storage_reservations",
        "upload_cleanup_failures",
        "scientific_blobs",
        "scientific_input_manifests",
        "scientific_manifest_chunks",
        "scientific_manifest_sources",
        "experiment_response_definitions",
        "experiment_response_spec_versions",
        "experiment_response_results",
        "experiment_response_value_changes",
        "response_job_batches",
        "response_jobs",
        "scientific_preparation_admissions",
        "staged_source_files",
        "staged_source_file_layouts",
        "source_profiles",
        "source_profile_revisions",
        "source_file_split_series",
        "jobs",
        "source_file_batch_files",
    }
)


class WorkspaceReadinessError(RuntimeError):
    """Raised when the runtime database lacks the final workspace boundary."""


def metric_catalog_size(connection: Connection) -> int:
    """Return how many rows the global bioprocess metric catalog holds."""
    return int(connection.execute(text("SELECT count(*) FROM measurement_types")).scalar_one())


def assert_metric_catalog_seeded(connection: Connection) -> int:
    """Return the ``measurement_types`` row count, failing when it is zero.

    Fatal, not degraded: with an empty catalog every upload reports success
    while normalizing nothing, which is what hid the fault in production.

    Raises:
        WorkspaceReadinessError: If the catalog is empty.
    """
    count = metric_catalog_size(connection)
    if count == 0:
        raise WorkspaceReadinessError(
            "Metric catalog is empty: ingestion would resolve no CSV columns and "
            "every run would curate zero measurements. Seed it with "
            "`python -m app.db.seeds.runner metrics`."
        )
    return count


def assert_workspace_schema_ready(connection: Connection) -> None:
    """Fail unless the connected application database has the final boundary."""
    revisions = set(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
    if revisions != {REQUIRED_REVISION}:
        raise WorkspaceReadinessError(
            f"Application database does not include {REQUIRED_REVISION}: "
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
        )
    )
    expected_columns = {table_name: "NO" for table_name in DIRECT_OWNER_TABLES}
    if owner_columns != expected_columns:
        raise WorkspaceReadinessError(
            "Application database has incomplete workspace ownership columns"
        )

    audit_columns = _rows_by_name(
        connection.execute(
            text(
                """
                SELECT column_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'audit_logs'
                  AND column_name = 'workspace_id'
                """
            )
        )
    )
    if audit_columns != {"workspace_id": "YES"}:
        raise WorkspaceReadinessError("Application database has incomplete workspace audit columns")


def _rows_by_name(rows: Iterable[tuple[str, str]]) -> Mapping[str, str]:
    return {name: value for name, value in rows}


def main() -> None:
    """Validate the database selected by the runtime DATABASE_URL."""
    with engine.connect() as connection:
        assert_workspace_schema_ready(connection)
        catalog_size = assert_metric_catalog_seeded(connection)
        status, reason = connection.execute(
            text("SELECT status, blocked_reason FROM system_recompute_state WHERE id = 1")
        ).one()
    print(f"Workspace enforcement schema includes {REQUIRED_REVISION}")
    print(f"Metric catalog contains {catalog_size} measurement types")
    print(f"System recompute {status}" + (f" ({reason})" if reason else ""))


if __name__ == "__main__":
    main()
