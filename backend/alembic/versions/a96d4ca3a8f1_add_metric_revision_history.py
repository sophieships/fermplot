"""Add metric revision history table and version counter.

Revision ID: a96d4ca3a8f1
Revises: 3df859b3ee6e
Create Date: 2026-03-23 21:15:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "a96d4ca3a8f1"
down_revision = "3df859b3ee6e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add mutable metric version tracking and revision snapshots."""
    op.add_column(
        "measurement_types",
        sa.Column("current_version", sa.Integer(), nullable=False, server_default="1"),
    )

    op.create_table(
        "metric_revisions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column(
            "measurement_type_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("measurement_types.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("changed_by", sa.String(length=255), nullable=False),
        sa.Column(
            "changed_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("change_note", sa.Text(), nullable=True),
        sa.UniqueConstraint(
            "measurement_type_id",
            "version",
            name="uq_metric_revisions_measurement_type_version",
        ),
    )

    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fermplot_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON metric_revisions TO fermplot_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """Remove metric revision history and version counter."""
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fermplot_app') THEN
                REVOKE ALL PRIVILEGES ON metric_revisions FROM fermplot_app;
            END IF;
        END $$;
        """
    )
    op.drop_table("metric_revisions")
    op.drop_column("measurement_types", "current_version")
