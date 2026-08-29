"""Add durable leases and bounded terminal state to ingestion jobs.

Revision ID: ingestion_job_leases_20260829_01
Revises: run_data_revision_20260829_01
Create Date: 2026-08-29

The downgrade exists for disposable migration tests. A durable database is
recovered from backup rather than rolled back through schema history.
"""

from alembic import op
import sqlalchemy as sa

revision = "ingestion_job_leases_20260829_01"
down_revision = "run_data_revision_20260829_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add committed lease, scheduling, and terminal-failure columns."""
    op.add_column("ingestion_jobs", sa.Column("lease_owner", sa.String(255)))
    op.add_column(
        "ingestion_jobs", sa.Column("claimed_at", sa.TIMESTAMP(timezone=True))
    )
    op.add_column(
        "ingestion_jobs", sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True))
    )
    op.add_column(
        "ingestion_jobs", sa.Column("heartbeat_at", sa.TIMESTAMP(timezone=True))
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column(
            "available_at",
            sa.TIMESTAMP(timezone=True),
            nullable=True,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column(
            "max_attempts", sa.Integer(), nullable=False, server_default=sa.text("5")
        ),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column(
            "terminal_failure",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column("ingestion_jobs", sa.Column("failure_kind", sa.String(30)))
    op.execute(
        "UPDATE ingestion_jobs "
        "SET available_at = COALESCE(created_at, CURRENT_TIMESTAMP) "
        "WHERE available_at IS NULL"
    )
    op.alter_column(
        "ingestion_jobs",
        "available_at",
        existing_type=sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    )
    op.create_check_constraint(
        "chk_ingestion_jobs_attempts_nonnegative",
        "ingestion_jobs",
        "job_attempt >= 0 AND max_attempts > 0",
    )
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY data_source_id
                       ORDER BY created_at DESC, id DESC
                   ) AS position
            FROM ingestion_jobs
            WHERE status IN ('pending', 'running')
        )
        UPDATE ingestion_jobs AS jobs
        SET status = 'superseded',
            completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP),
            lease_owner = NULL,
            lease_expires_at = NULL,
            heartbeat_at = NULL
        FROM ranked
        WHERE jobs.id = ranked.id AND ranked.position > 1
        """
    )
    op.drop_index("idx_ingestion_jobs_claim", table_name="ingestion_jobs")
    op.create_index(
        "idx_ingestion_jobs_claim",
        "ingestion_jobs",
        ["status", "available_at", "created_at"],
    )
    op.create_index(
        "uq_ingestion_jobs_active_source",
        "ingestion_jobs",
        ["data_source_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'running')"),
    )


def downgrade() -> None:
    """Remove queue lease state from a disposable database."""
    op.drop_index("uq_ingestion_jobs_active_source", table_name="ingestion_jobs")
    op.drop_index("idx_ingestion_jobs_claim", table_name="ingestion_jobs")
    op.create_index(
        "idx_ingestion_jobs_claim",
        "ingestion_jobs",
        ["status", "created_at"],
    )
    op.drop_constraint(
        "chk_ingestion_jobs_attempts_nonnegative", "ingestion_jobs", type_="check"
    )
    for column in (
        "failure_kind",
        "terminal_failure",
        "max_attempts",
        "available_at",
        "heartbeat_at",
        "lease_expires_at",
        "claimed_at",
        "lease_owner",
    ):
        op.drop_column("ingestion_jobs", column)
