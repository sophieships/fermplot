"""Drop screening import: its batch, item and attempt tables, guards and declarations.

Every screening batch, item and attempt is lost, with the four screening functions and
their triggers and the ``screening_import`` audit rows, which the narrowed audit target
check would otherwise refuse. Three declarations only screening wrote are dropped with
their checks and index: ``runs.execution_kind``, ``acquisitions.placement`` and
``acquisitions.acquired_ts_utc``, and so is ``uq_samples_id_run``, which only the item
foreign keys used. Runs, samples, acquisitions, assay results, data sources and uploaded
files a publication wrote stay as ordinary records. Alpha needs no corpus reload: the
corpus writes none of what this drops.

The downgrade recreates the empty screening schema as revisions
``screening_imports_20260906_01`` and ``screening_running_20261108_01`` left it, so older
revisions can still be reached; the dropped rows and declarations do not come back, and
every run's execution kind returns as ``unknown``.

Revision ID: drop_screening_20261109_01
Revises: measurement_channels_20261109_01
Create Date: 2026-11-09
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "drop_screening_20261109_01"
down_revision = "measurement_channels_20261109_01"
branch_labels = None
depends_on = None

TARGET_TYPES = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "derived_metric", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "pilot_catalogue_plan", "process_phase", "report_publication", "response_job",
    "retained_storage", "run", "run_event", "sample", "scientific_rate_unit",
    "system_setting", "unit", "upload", "user",
)
PREVIOUS_TARGET_TYPES = tuple(sorted((*TARGET_TYPES, "screening_import")))
TABLES = ("screening_import_attempts", "screening_import_items", "screening_import_batches")
FUNCTIONS = (
    "fermplot_guard_screening_running_attempt",
    "fermplot_screening_item_evidence",
    "fermplot_screening_published_immutable",
)


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def _revision(filename: str, name: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _screening_revision():
    return _revision("0032_screening_imports.py", "screening_imports_20260906_01")


def upgrade() -> None:
    """Drop the screening tables, guards and declarations, then narrow the audit targets."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TRIGGER trg_screening_source_identity ON public.data_sources")
    op.execute("DROP FUNCTION public.fermplot_screening_source_identity()")
    for table in TABLES:
        op.drop_table(table)
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{function}()")
    op.drop_constraint("uq_samples_id_run", "samples", type_="unique")
    screening = _screening_revision()
    screening._replace_acquisition_immutability(screening._ACQUISITION_IDENTITY)
    op.drop_index("uq_acquisitions_placed_well", table_name="acquisitions")
    op.drop_constraint("chk_acquisitions_placement_replicate", "acquisitions", type_="check")
    op.drop_constraint("chk_acquisitions_placement", "acquisitions", type_="check")
    op.drop_column("acquisitions", "acquired_ts_utc")
    op.drop_column("acquisitions", "placement")
    op.drop_constraint("chk_runs_execution_kind", "runs", type_="check")
    op.drop_column("runs", "execution_kind")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'screening_import'")
    _audit_targets(TARGET_TYPES)


def downgrade() -> None:
    """Recreate the empty screening schema and readmit its audit target."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _audit_targets(PREVIOUS_TARGET_TYPES)
    screening = _screening_revision()
    op.add_column(
        "runs",
        sa.Column("execution_kind", sa.String(20), nullable=False, server_default="unknown"),
    )
    op.create_check_constraint(
        "chk_runs_execution_kind",
        "runs",
        "execution_kind IN ('vessel', 'culture_well', 'unknown')",
    )
    op.add_column("acquisitions", sa.Column("placement", JSONB, nullable=True))
    op.add_column(
        "acquisitions", sa.Column("acquired_ts_utc", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        "chk_acquisitions_placement",
        "acquisitions",
        "placement IS NULL OR ("
        "jsonb_typeof(placement) = 'object' "
        "AND placement->'schema_version' = '1'::jsonb "
        "AND jsonb_typeof(placement->'plate_key') = 'string' "
        "AND jsonb_typeof(placement->'well') = 'string' "
        "AND placement->>'kind' IN ('assay_well', 'culture_well') "
        "AND length(placement->>'plate_key') BETWEEN 1 AND 120 "
        f"AND placement->>'well' ~ '{screening._WELL}') IS TRUE",
    )
    op.create_check_constraint(
        "chk_acquisitions_placement_replicate",
        "acquisitions",
        "placement IS NULL "
        "OR (placement->>'kind' = 'assay_well') = (technical_replicate_label IS NOT NULL)",
    )
    op.create_index(
        "uq_acquisitions_placed_well",
        "acquisitions",
        [
            "run_id",
            sa.text("(placement->>'plate_key')"),
            sa.text("(placement->>'well')"),
            sa.text("coalesce(technical_replicate_label, '')"),
        ],
        unique=True,
        postgresql_where=sa.text("placement IS NOT NULL"),
    )
    screening._replace_acquisition_immutability(
        (*screening._ACQUISITION_IDENTITY, "placement", "acquired_ts_utc")
    )
    op.create_unique_constraint("uq_samples_id_run", "samples", ["id", "run_id"])
    screening._batches()
    screening._items()
    screening._attempts()
    screening._publication_guards()
    _revision("0074_screening_running_attempt.py", "screening_running_20261108_01").upgrade()
