"""Name the principal and the command receipt on each audit row.

Adds the nullable ``audit_logs.principal_id`` and ``audit_logs.receipt_id`` and a partial
index on ``receipt_id``. Neither has a foreign key: a command stages its audit row before
it inserts its receipt, and the ledger outlives the rows it names (ADR-0009). Rows written
before the revision keep both null.

Alpha needs no corpus reload: the revision only adds columns, and no reader depends on
them.

The downgrade drops the index and both columns; the ids they held do not come back.

Revision ID: audit_attribution_20261119_01
Revises: drop_affected_ids_20261116_01
Create Date: 2026-11-19
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "audit_attribution_20261119_01"
down_revision = "drop_affected_ids_20261116_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add both columns and index the receipt."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("audit_logs", sa.Column("principal_id", UUID(as_uuid=True), nullable=True))
    op.add_column("audit_logs", sa.Column("receipt_id", UUID(as_uuid=True), nullable=True))
    op.create_index(
        "idx_audit_logs_receipt",
        "audit_logs",
        ["receipt_id"],
        postgresql_where=sa.text("receipt_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop the index and both columns."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("idx_audit_logs_receipt", table_name="audit_logs")
    op.drop_column("audit_logs", "receipt_id")
    op.drop_column("audit_logs", "principal_id")
