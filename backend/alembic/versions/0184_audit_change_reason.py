"""Add optional ``change_reason`` and ``change_reason_note`` columns to ``audit_logs``.

Alpha needs no corpus reload. Both columns are nullable so existing audit rows and
unmigrated mutation endpoints remain valid while command families adopt structured
change reasons.

Revision ID: audit_change_reason_20261228
Revises: drop_measurement_rows_20261228
"""

import sqlalchemy as sa
from alembic import op

revision = "audit_change_reason_20261228"
down_revision = "drop_measurement_rows_20261228"
branch_labels = None
depends_on = None

_CHANGE_REASON_CHECK = (
    "change_reason IS NULL OR change_reason IN ("
    "'correction', 'recalibration', 'data_curation', 'protocol_update', 'cleanup', 'other'"
    ")"
)
_CHANGE_REASON_NOTE_CHECK = (
    "(change_reason_note IS NULL OR ("
    "change_reason IS NOT NULL "
    "AND length(btrim(change_reason_note)) > 0 "
    "AND char_length(change_reason_note) <= 500"
    ")) AND ("
    "change_reason IS DISTINCT FROM 'other' "
    "OR (change_reason_note IS NOT NULL AND length(btrim(change_reason_note)) > 0)"
    ")"
)


def upgrade() -> None:
    """Add change-reason columns and check constraints to ``audit_logs``."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("audit_logs", sa.Column("change_reason", sa.String(length=64), nullable=True))
    op.add_column("audit_logs", sa.Column("change_reason_note", sa.Text(), nullable=True))
    op.create_check_constraint(
        "chk_audit_logs_change_reason",
        "audit_logs",
        _CHANGE_REASON_CHECK,
    )
    op.create_check_constraint(
        "chk_audit_logs_change_reason_note",
        "audit_logs",
        _CHANGE_REASON_NOTE_CHECK,
    )


def downgrade() -> None:
    """Drop change-reason check constraints and columns from ``audit_logs``."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("chk_audit_logs_change_reason_note", "audit_logs", type_="check")
    op.drop_constraint("chk_audit_logs_change_reason", "audit_logs", type_="check")
    op.drop_column("audit_logs", "change_reason_note")
    op.drop_column("audit_logs", "change_reason")
