"""Store the stated additions of a run solution and admit their audit target.

Existing solutions start with no additions. Alpha needs no corpus reload.

Revision ID: solution_additions_20261202_01
Revises: addition_units_20261202_01
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "solution_additions_20261202_01"
down_revision = "addition_units_20261202_01"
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
    """Create the additions table and widen the audit target check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "run_solution_additions",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("solution_id", uuid, nullable=False),
        sa.Column("run_id", uuid, nullable=False),
        sa.Column("time_hours", sa.Float(), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("unit_id", uuid, sa.ForeignKey("units.id"), nullable=False),
        sa.Column("principal_id", uuid, nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("declared_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["solution_id", "run_id"],
            ["run_solutions.id", "run_solutions.run_id"],
            name="run_solution_additions_solution_id_fkey",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "time_hours > '-Infinity' AND time_hours < 'Infinity'",
            name="chk_run_solution_additions_time",
        ),
        sa.CheckConstraint(
            "amount > 0 AND amount < 'Infinity'", name="chk_run_solution_additions_amount"
        ),
    )
    op.create_index(
        "ix_run_solution_additions_solution_time",
        "run_solution_additions",
        ["solution_id", "time_hours"],
    )
    _audit_targets((*_TARGETS, "run_solution", "run_solution_addition"))


def downgrade() -> None:
    """Remove additions and their audit rows and restore the audit target check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'run_solution_addition'")
    _audit_targets((*_TARGETS, "run_solution"))
    op.drop_table("run_solution_additions")
