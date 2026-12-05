"""Retain sample and assay corrections with their run-owned observations.

Existing observations and values stay intact. Alpha needs no corpus reload.
Downgrade is safe only while both tables have no correction history.

Revision ID: sample_corrections_20261205_01
Revises: factor_bindings_20261205_01
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "sample_corrections_20261205_01"
down_revision = "factor_bindings_20261205_01"
branch_labels = None
depends_on = None

_TABLES = ("samples", "assay_results")


def upgrade() -> None:
    """Allow corrections while keeping evidence on its owning row."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column("correction_history", JSONB(), server_default="[]", nullable=False),
        )
        op.create_check_constraint(
            f"chk_{table}_correction_history", table, "jsonb_typeof(correction_history) = 'array'"
        )


def downgrade() -> None:
    """Refuse to discard recorded corrections."""
    db = op.get_bind()
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE samples, assay_results IN ACCESS EXCLUSIVE MODE")
    for table in _TABLES:
        if db.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE correction_history <> '[]'::jsonb)")):
            raise RuntimeError("Assay or sample correction history requires a backup to downgrade")
    for table in reversed(_TABLES):
        op.drop_constraint(f"chk_{table}_correction_history", table, type_="check")
        op.drop_column(table, "correction_history")
