"""Workspace run templates and draft provenance. Alpha needs no corpus reload.

Revision ID: run_templates_20261231
Revises: reference_sets_20261231
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "run_templates_20261231"
down_revision = "reference_sets_20261231"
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
    "'run_gas_source', 'vessel', 'workspace', 'reference_set'"
)


def _audit_targets(targets: str) -> None:
    name = "audit_logs_target_type_check"
    op.drop_constraint(name, "audit_logs", type_="check")
    op.create_check_constraint(name, "audit_logs", f"target_type IN ({targets})")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _audit_targets(_PREVIOUS_TARGETS + ", 'run_template'")
    op.create_table(
        "run_templates",
        sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            sa.UUID(),
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("vessel_id", sa.UUID()),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("record_revision", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("setup", JSONB(), nullable=False),
        sa.UniqueConstraint("id", "workspace_id", name="uq_run_templates_id_workspace"),
        sa.ForeignKeyConstraint(
            ["vessel_id", "workspace_id"],
            ["vessels.id", "vessels.workspace_id"],
            name="run_templates_vessel_fkey",
        ),
    )
    op.create_index(
        "uq_run_templates_name",
        "run_templates",
        ["workspace_id", sa.text("lower(name)")],
        unique=True,
    )
    op.add_column("runs", sa.Column("template_id", sa.UUID()))
    op.create_foreign_key(
        "runs_template_fkey",
        "runs",
        "run_templates",
        ["template_id", "workspace_id"],
        ["id", "workspace_id"],
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM run_templates)")):
        raise RuntimeError("Downgrade would discard run templates.")
    _audit_targets(_PREVIOUS_TARGETS)
    op.drop_column("runs", "template_id")
    op.drop_table("run_templates")
