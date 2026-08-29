"""Add the authoritative scientific freshness counter to runs.

Revision ID: run_data_revision_20260829_01
Revises: pre_user_20260827_01
Create Date: 2026-08-29

The downgrade exists for disposable migration tests. A durable database is
recovered from backup rather than rolled back through schema history.
"""

from alembic import op
import sqlalchemy as sa

revision = "run_data_revision_20260829_01"
down_revision = "pre_user_20260827_01"
branch_labels = None
depends_on = None

CONSTRAINT_NAME = "chk_runs_data_revision_nonnegative"


def upgrade() -> None:
    """Add and backfill the monotonic run data revision."""
    op.add_column(
        "runs",
        sa.Column(
            "data_revision",
            sa.BigInteger(),
            nullable=True,
            server_default=sa.text("0"),
        ),
    )
    op.execute("UPDATE runs SET data_revision = 0 WHERE data_revision IS NULL")
    op.alter_column(
        "runs",
        "data_revision",
        existing_type=sa.BigInteger(),
        nullable=False,
        server_default=sa.text("0"),
    )
    op.create_check_constraint(
        CONSTRAINT_NAME,
        "runs",
        "data_revision >= 0",
    )


def downgrade() -> None:
    """Remove the counter only when rebuilding a disposable test database."""
    op.drop_constraint(CONSTRAINT_NAME, "runs", type_="check")
    op.drop_column("runs", "data_revision")
