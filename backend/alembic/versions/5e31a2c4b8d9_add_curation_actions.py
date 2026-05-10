"""Add curation action ledger.

Revision ID: 5e31a2c4b8d9
Revises: 3a1f2c9d4e5b
Create Date: 2026-05-10 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "5e31a2c4b8d9"
down_revision = "3a1f2c9d4e5b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the curation action ledger table."""
    op.create_table(
        "curation_actions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            nullable=False,
        ),
        sa.Column("action_type", sa.String(length=50), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="applied",
            nullable=False,
        ),
        sa.Column("actor", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "affected_measurement_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("selection_query", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("before_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("audit_target_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reversed_action_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reversed_by_action_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action_type IN ("
            "'mark_invalid',"
            "'mark_suspect',"
            "'restore_quality',"
            "'add_deviation_note',"
            "'edit_value',"
            "'reverse_action'"
            ")",
            name="chk_curation_actions_action_type",
        ),
        sa.CheckConstraint(
            "status IN ('applied','reversed','failed')",
            name="chk_curation_actions_status",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_action_id"],
            ["curation_actions.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by_action_id"],
            ["curation_actions.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_curation_actions_action_type",
        "curation_actions",
        ["action_type"],
        unique=False,
    )
    op.create_index(
        "idx_curation_actions_created_at",
        "curation_actions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "idx_curation_actions_status",
        "curation_actions",
        ["status"],
        unique=False,
    )


def downgrade() -> None:
    """Remove the curation action ledger table."""
    op.drop_index("idx_curation_actions_status", table_name="curation_actions")
    op.drop_index("idx_curation_actions_created_at", table_name="curation_actions")
    op.drop_index("idx_curation_actions_action_type", table_name="curation_actions")
    op.drop_table("curation_actions")
