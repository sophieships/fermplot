"""Add actor column to ingestion_jobs.

Revision ID: 0010
Revises: 0009
Create Date: 2026-03-03 00:00:00
"""

from alembic import op
import sqlalchemy as sa


revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add nullable actor field for ingestion job audit trail."""
    op.add_column("ingestion_jobs", sa.Column("actor", sa.String(255), nullable=True))
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ingestion_jobs TO fermplot_app")


def downgrade() -> None:
    """Remove actor field from ingestion_jobs."""
    op.drop_column("ingestion_jobs", "actor")
