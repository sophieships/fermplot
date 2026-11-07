"""Pair a session family's revocation time with its reason.

``user_sessions`` gains the CHECK every writer already obeys: ``revoked_at`` and
``revoked_reason`` are both NULL while the family is live and both set once it is revoked.
A row that breaks the pairing is corrected first, failing closed: a reason without a time
is revoked now, and a time without a reason records ``unrecorded``.

Revision ID: session_revocation_20261107_01
Revises: single_reversal_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "session_revocation_20261107_01"
down_revision = "single_reversal_20261107_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Correct unpaired rows, then add the pairing check."""
    op.execute(
        "UPDATE user_sessions SET revoked_at = now() "
        "WHERE revoked_at IS NULL AND revoked_reason IS NOT NULL"
    )
    op.execute(
        "UPDATE user_sessions SET revoked_reason = 'unrecorded' "
        "WHERE revoked_at IS NOT NULL AND revoked_reason IS NULL"
    )
    op.execute(
        "ALTER TABLE user_sessions ADD CONSTRAINT chk_user_sessions_revocation_coherent "
        "CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))"
    )


def downgrade() -> None:
    """Drop the check; corrected rows keep their values."""
    op.execute("ALTER TABLE user_sessions DROP CONSTRAINT chk_user_sessions_revocation_coherent")
