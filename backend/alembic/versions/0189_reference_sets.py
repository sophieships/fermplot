"""Named workspace reference runs. Alpha needs no corpus reload."""

import sqlalchemy as sa

from alembic import op

revision = "reference_sets_20261231"
down_revision = "treatment_comparison_20261230"
branch_labels = None
depends_on = None


_PREVIOUS_TARGETS = (
    "'access_request', 'artifact', 'artifact_request', 'assay_result', 'board', "
    "'curation_action', 'data_source', 'delegated_credential', 'experiment', 'ingestion_job', "
    "'measurement', 'metric', 'metric_quality_rules', 'metric_mapping', 'organism', "
    "'pilot_catalogue_plan', 'process_phase', 'report_publication', 'response_job', "
    "'retained_storage', 'run', 'run_event', 'run_calibration', 'run_solution', "
    "'run_solution_addition', 'run_volume_source', 'sample', 'scientific_rate_unit', "
    "'source_profile', 'species', 'system_command', 'system_setting', 'unit', 'upload', 'user', "
    "'run_gas_source', 'vessel', 'workspace'"
)


def _audit_targets(targets: str) -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    name = "audit_logs_target_type_check"
    op.drop_constraint(name, "audit_logs", type_="check")
    op.create_check_constraint(name, "audit_logs", f"target_type IN ({targets})")


def upgrade() -> None:
    _audit_targets(f"{_PREVIOUS_TARGETS}, 'reference_set'")
    op.create_table(
        "reference_sets",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("record_revision", sa.Integer, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.UniqueConstraint("id", "workspace_id"),
        sa.UniqueConstraint("workspace_id", "name"),
    )
    op.create_table(
        "reference_members",
        sa.Column("set_id", sa.UUID, primary_key=True),
        sa.Column("run_id", sa.UUID, primary_key=True),
        sa.Column("workspace_id", sa.UUID, nullable=False),
        sa.ForeignKeyConstraint(
            ["set_id", "workspace_id"],
            ["reference_sets.id", "reference_sets.workspace_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"], ["runs.id", "runs.workspace_id"], ondelete="CASCADE"
        ),
    )


def downgrade() -> None:
    _audit_targets(_PREVIOUS_TARGETS)
    op.drop_table("reference_members")
    op.drop_table("reference_sets")
