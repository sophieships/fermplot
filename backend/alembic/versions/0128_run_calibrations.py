"""Store run calibrations and admit their audit target.

Existing runs start with no calibration. Alpha needs no corpus reload.

Revision ID: run_calibrations_20261202_01
Revises: solution_additions_20261202_01
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "run_calibrations_20261202_01"
down_revision = "solution_additions_20261202_01"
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


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in sorted(values))
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
        f"CHECK (target_type IN ({members}))"
    )


def upgrade() -> None:
    """Create the calibrations table and widen the audit target check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "run_calibrations",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("workspace_id", uuid, nullable=False),
        sa.Column("run_id", uuid, nullable=False),
        sa.Column("metric_id", uuid, sa.ForeignKey("measurement_types.id"), nullable=False),
        sa.Column("g_per_l_per_unit", sa.Float(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("principal_id", uuid, nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("declared_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "metric_id", name="uq_run_calibrations_run_metric"),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="run_calibrations_run_id_fkey",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "g_per_l_per_unit > 0 AND g_per_l_per_unit < 'Infinity'",
            name="chk_run_calibrations_factor",
        ),
        sa.CheckConstraint(
            "length(btrim(note)) BETWEEN 1 AND 500",
            name="chk_run_calibrations_note",
        ),
    )
    _audit_targets((*_TARGETS, "run_solution", "run_solution_addition", "run_calibration"))


def downgrade() -> None:
    """Remove calibrations and their audit rows and restore the audit target check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'run_calibration'")
    _audit_targets((*_TARGETS, "run_solution", "run_solution_addition"))
    op.drop_table("run_calibrations")
