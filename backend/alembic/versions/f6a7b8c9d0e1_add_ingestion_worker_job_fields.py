"""Add ingestion worker retry metadata.

Revision ID: f6a7b8c9d0e1
Revises: e4f5a6b7c8d9
Create Date: 2026-05-13 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op


revision = "f6a7b8c9d0e1"
down_revision = "e4f5a6b7c8d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add additive retry/error metadata for worker-claimed ingestion jobs."""
    op.add_column(
        "ingestion_jobs",
        sa.Column("job_attempt", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("last_error_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("last_error_type", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("last_error_message", sa.Text(), nullable=True),
    )
    op.create_index(
        "idx_ingestion_jobs_claim",
        "ingestion_jobs",
        ["status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Remove worker retry/error metadata from ingestion jobs."""
    op.drop_index("idx_ingestion_jobs_claim", table_name="ingestion_jobs")
    op.drop_column("ingestion_jobs", "last_error_message")
    op.drop_column("ingestion_jobs", "last_error_type")
    op.drop_column("ingestion_jobs", "last_error_at")
    op.drop_column("ingestion_jobs", "job_attempt")
