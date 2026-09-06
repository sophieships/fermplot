"""Validate the application database before workspace enforcement starts."""

from __future__ import annotations

from collections.abc import Mapping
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
        "data_sources",
        "experiment_changes",
        "experiment_completion_snapshots",
        "ingestion_upload_destinations",
        "experiment_design_units",
        "experiment_reference_runs",
        "experiment_unit_bindings",
        "experiments",
        "factor_definition_versions",
        "factor_definitions",
        "measurements",
        "runs",
        "uploaded_files",
        "scientific_storage_budgets",
        "scientific_storage_reservations",
        "scientific_blobs",
        "scientific_input_manifests",
        "scientific_manifest_chunks",
        "scientific_manifest_sources",
        "experiment_response_definitions",
        "experiment_response_spec_versions",
        "experiment_response_results",
        "response_job_batches",
        "response_jobs",
        "response_job_attempts",
        "scientific_preparation_admissions",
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
REQUIRED_AUDIT_FUNCTION_SIGNATURES = frozenset(
    {
        (
            "audit_log_compute_hash_v2",
            "timestamp with time zone, character varying, character varying, "
            "character varying, character varying, jsonb, jsonb, character varying, "
            "character varying, character varying, uuid, character varying",
            "character varying",
        ),
    }
)


class WorkspaceReadinessError(RuntimeError):
    """Raised when the runtime database lacks the final workspace boundary."""


def metric_catalog_size(connection: Connection) -> int:
    """Return how many rows the global bioprocess metric catalog holds."""
    return int(
        connection.execute(text("SELECT count(*) FROM measurement_types")).scalar_one()
    )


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
    revisions = set(
        connection.execute(text("SELECT version_num FROM alembic_version")).scalars()
    )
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
                  AND trigger.tgenabled IN ('O', 'A')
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

    audit_function_signatures = set(
        connection.execute(
            text(
                """
                SELECT
                    procedure.proname,
                    pg_catalog.oidvectortypes(procedure.proargtypes),
                    pg_catalog.format_type(procedure.prorettype, NULL)
                FROM pg_proc AS procedure
                JOIN pg_namespace AS namespace
                  ON namespace.oid = procedure.pronamespace
                WHERE namespace.nspname = 'public'
                  AND procedure.proname = ANY(:function_names)
                """
            ),
            {
                "function_names": sorted(
                    signature[0] for signature in REQUIRED_AUDIT_FUNCTION_SIGNATURES
                )
            },
        ).all()
    )
    if not REQUIRED_AUDIT_FUNCTION_SIGNATURES.issubset(audit_function_signatures):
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
        catalog_size = assert_metric_catalog_seeded(connection)
    print(f"Workspace enforcement schema includes {REQUIRED_REVISION}")
    print(f"Metric catalog contains {catalog_size} measurement types")


if __name__ == "__main__":
    main()
