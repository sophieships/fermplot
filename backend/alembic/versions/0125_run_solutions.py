"""Store run-owned solutions and their composition and admit their audit target.

Deleting a run deletes its solutions and lines. Nested lines can name only a stock
from their own run. Existing runs start with no declarations. Alpha needs no corpus
reload.

Revision ID: run_solutions_20261202_01
Revises: solution_units_20261202_01
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "run_solutions_20261202_01"
down_revision = "solution_units_20261202_01"
branch_labels = None
depends_on = None

_TARGETS = (
    "access_request",
    "artifact",
    "artifact_request",
    "assay_result",
    "board",
    "curation_action",
    "data_source",
    "delegated_credential",
    "experiment",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_quality_rules",
    "metric_mapping",
    "organism",
    "pilot_catalogue_plan",
    "process_phase",
    "report_publication",
    "response_job",
    "retained_storage",
    "run",
    "run_event",
    "sample",
    "scientific_rate_unit",
    "source_profile",
    "species",
    "system_setting",
    "unit",
    "upload",
    "user",
    "run_volume_source",
)

_DENSITY = (
    "(density_g_per_l IS NULL) = (density_source IS NULL) "
    "AND (density_g_per_l IS NULL OR (density_g_per_l > 0 AND density_g_per_l < 'Infinity'))"
)
_DENSITY_SOURCE = "density_source IS NULL OR length(btrim(density_source)) BETWEEN 1 AND 500"
_BOTTLE_CHANGES = (
    "bottle_change_hours IS NULL OR (resolution_g IS NOT NULL "
    "AND array_ndims(bottle_change_hours) = 1 AND cardinality(bottle_change_hours) BETWEEN 1 AND 500 "
    "AND array_position(bottle_change_hours, NULL) IS NULL "
    "AND NOT ('Infinity'::float8 = ANY(bottle_change_hours) "
    "OR '-Infinity'::float8 = ANY(bottle_change_hours) "
    "OR 'NaN'::float8 = ANY(bottle_change_hours)))"
)


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in sorted(values))
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
        f"CHECK (target_type IN ({members}))"
    )


def upgrade() -> None:
    """Create the solutions and lines and widen the audit target check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "run_solutions",
        sa.Column("id", uuid, server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("workspace_id", uuid, nullable=False),
        sa.Column("run_id", uuid, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("channel_metric_id", uuid, sa.ForeignKey("measurement_types.id")),
        sa.Column("density_g_per_l", sa.Float()),
        sa.Column("density_source", sa.Text()),
        sa.Column("lot", sa.String(200)),
        sa.Column("resolution_g", sa.Float()),
        sa.Column("bottle_change_hours", postgresql.ARRAY(sa.Float())),
        sa.Column("principal_id", uuid, nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("declared_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.UniqueConstraint("id", "run_id", name="uq_run_solutions_id_run"),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="run_solutions_run_id_fkey",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("length(btrim(name)) > 0", name="chk_run_solutions_name"),
        sa.CheckConstraint(_DENSITY, name="chk_run_solutions_density"),
        sa.CheckConstraint(_DENSITY_SOURCE, name="chk_run_solutions_density_source"),
        sa.CheckConstraint("lot IS NULL OR length(btrim(lot)) > 0", name="chk_run_solutions_lot"),
        sa.CheckConstraint(
            "resolution_g IS NULL OR (resolution_g > 0 AND resolution_g < 'Infinity')",
            name="chk_run_solutions_resolution",
        ),
        sa.CheckConstraint(_BOTTLE_CHANGES, name="chk_run_solutions_bottle_changes"),
    )
    op.create_index(
        "uq_run_solutions_run_name",
        "run_solutions",
        ["run_id", sa.text("lower(name)")],
        unique=True,
    )
    op.create_table(
        "run_solution_lines",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("solution_id", uuid, nullable=False),
        sa.Column("run_id", uuid, nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("species_code", sa.String(50), sa.ForeignKey("species.code")),
        sa.Column("nested_solution_id", uuid),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit_id", uuid, sa.ForeignKey("units.id"), nullable=False),
        sa.Column("used_by_cells", sa.String(3)),
        sa.Column("density_g_per_l", sa.Float()),
        sa.Column("density_source", sa.Text()),
        sa.UniqueConstraint("solution_id", "position", name="uq_run_solution_lines_position"),
        sa.ForeignKeyConstraint(
            ["solution_id", "run_id"],
            ["run_solutions.id", "run_solutions.run_id"],
            name="run_solution_lines_solution_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["nested_solution_id", "run_id"],
            ["run_solutions.id", "run_solutions.run_id"],
            name="run_solution_lines_nested_solution_id_fkey",
            ondelete="NO ACTION",
        ),
        sa.CheckConstraint("position >= 0", name="chk_run_solution_lines_position"),
        sa.CheckConstraint(
            "value >= 0 AND value < 'Infinity'", name="chk_run_solution_lines_value"
        ),
        sa.CheckConstraint(
            "used_by_cells IS NULL OR "
            "(species_code IS NOT NULL AND used_by_cells IN ('yes', 'no'))",
            name="chk_run_solution_lines_usage",
        ),
        sa.CheckConstraint(
            f"({_DENSITY}) AND (density_g_per_l IS NULL OR species_code IS NOT NULL)",
            name="chk_run_solution_lines_density",
        ),
        sa.CheckConstraint(_DENSITY_SOURCE, name="chk_run_solution_lines_density_source"),
        sa.CheckConstraint(
            "(species_code IS NULL) <> (nested_solution_id IS NULL)",
            name="chk_run_solution_lines_target",
        ),
        sa.CheckConstraint(
            "nested_solution_id IS NULL OR nested_solution_id <> solution_id",
            name="chk_run_solution_lines_not_itself",
        ),
    )
    _audit_targets((*_TARGETS, "run_solution"))


def downgrade() -> None:
    """Delete solution audit rows, restore the audit check and drop both tables."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'run_solution'")
    _audit_targets(_TARGETS)
    op.drop_table("run_solution_lines")
    op.drop_table("run_solutions")
