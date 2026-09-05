"""Fence ingestion attempts with a lease token and encode the lifecycle in the schema.

Revision ID: lease_token_20260904_01
Revises: dup_ts_index_20260904_01
Create Date: 2026-09-04

``lease_token`` identifies one attempt, not one worker. A worker that lost its
lease and a worker that reclaimed the job share the same ``lease_owner`` string
whenever a process is restarted under its old identity, so ownership alone cannot
tell a live attempt from a stale one. Every heartbeat, progress write, and the
terminal publication compares the token as well as the owner, and a write that
matches no row means the attempt no longer owns the job.

A running row that already holds a lease is backfilled with a fresh token so
every live attempt is fenced from the moment this revision lands.

The downgrade exists for disposable migration tests, not for durable databases.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "lease_token_20260904_01"
down_revision = "dup_ts_index_20260904_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the attempt lease token and fence every live attempt."""
    op.add_column(
        "ingestion_jobs",
        sa.Column("lease_token", postgresql.UUID(as_uuid=True)),
    )
    op.execute(
        """
        UPDATE ingestion_jobs
        SET lease_token = gen_random_uuid()
        WHERE status = 'running' AND lease_owner IS NOT NULL
        """
    )


def downgrade() -> None:
    """Remove the attempt lease token from a disposable database."""
    op.drop_column("ingestion_jobs", "lease_token")
