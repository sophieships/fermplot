"""Add species revisions and admit the ``species`` audit target.

One additive table, platform data: ``species_revisions``, the snapshot of a row before
each edit, keyed by the row's code and version. The audit log admits the ``species``
target. No stored row changes, so alpha needs no operator step, no corpus reload and no
restamp.

The downgrade deletes the ``species`` audit rows, which the narrowed target check would
refuse, and drops the table.

Revision ID: species_revisions_20261127_01
Revises: species_20261127_01
Create Date: 2026-11-27
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "species_revisions_20261127_01"
down_revision = "species_20261127_01"
branch_labels = None
depends_on = None

_TARGETS = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "organism", "pilot_catalogue_plan", "process_phase", "report_publication",
    "response_job", "retained_storage", "run", "run_event", "sample",
    "scientific_rate_unit", "source_profile", "system_setting", "unit", "upload", "user",
)


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in sorted(values))
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def upgrade() -> None:
    """Add the revisions table and admit the species audit target."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "species_revisions",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("species_code", sa.String(50), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("changed_by", sa.String(255), nullable=False),
        sa.Column(
            "changed_at", sa.TIMESTAMP(timezone=True), nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["species_code"], ["species.code"], name="species_revisions_species_code_fkey",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("species_code", "version", name="uq_species_revisions_version"),
    )
    _audit_targets((*_TARGETS, "species"))


def downgrade() -> None:
    """Delete the species audit rows, narrow the target check and drop the table."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'species'")
    _audit_targets(_TARGETS)
    op.drop_table("species_revisions")
