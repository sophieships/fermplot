"""Migrate run_metrics from file_id to run_id.

Revision ID: 3df859b3ee6e
Revises: 0012
Create Date: 2026-03-23 19:52:40.117315
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "3df859b3ee6e"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Replace run_metrics.file_id with run_metrics.run_id."""
    op.add_column(
        "run_metrics",
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("runs.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("idx_run_metrics_run", "run_metrics", ["run_id"])

    # If a file was ingested multiple times, keep the newest data source mapping.
    op.execute(
        sa.text(
            """
            UPDATE run_metrics AS rm
            SET run_id = ds.run_id
            FROM (
                SELECT DISTINCT ON (uploaded_file_id)
                    uploaded_file_id,
                    run_id
                FROM data_sources
                WHERE uploaded_file_id IS NOT NULL
                ORDER BY uploaded_file_id, created_at DESC NULLS LAST, id DESC
            ) AS ds
            WHERE rm.file_id = ds.uploaded_file_id
            """
        )
    )

    bind = op.get_bind()
    unresolved = bind.execute(
        sa.text("SELECT COUNT(*) FROM run_metrics WHERE run_id IS NULL")
    ).scalar()
    if unresolved:
        raise RuntimeError(f"Unable to backfill run_metrics.run_id for {unresolved} rows")

    op.alter_column(
        "run_metrics",
        "run_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
    op.drop_index("idx_run_metrics_file", table_name="run_metrics")
    op.drop_column("run_metrics", "file_id")


def downgrade() -> None:
    """Restore run_metrics.file_id and remove run_metrics.run_id."""
    op.add_column(
        "run_metrics",
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("uploaded_files.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("idx_run_metrics_file", "run_metrics", ["file_id"])

    # If a run has multiple uploaded files, keep the newest linked data source.
    op.execute(
        sa.text(
            """
            UPDATE run_metrics AS rm
            SET file_id = ds.uploaded_file_id
            FROM (
                SELECT DISTINCT ON (run_id)
                    run_id,
                    uploaded_file_id
                FROM data_sources
                WHERE uploaded_file_id IS NOT NULL
                ORDER BY run_id, created_at DESC NULLS LAST, id DESC
            ) AS ds
            WHERE rm.run_id = ds.run_id
            """
        )
    )

    bind = op.get_bind()
    unresolved = bind.execute(
        sa.text("SELECT COUNT(*) FROM run_metrics WHERE file_id IS NULL")
    ).scalar()
    if unresolved:
        raise RuntimeError(f"Unable to backfill run_metrics.file_id for {unresolved} rows")

    op.alter_column(
        "run_metrics",
        "file_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
    op.drop_index("idx_run_metrics_run", table_name="run_metrics")
    op.drop_column("run_metrics", "run_id")
