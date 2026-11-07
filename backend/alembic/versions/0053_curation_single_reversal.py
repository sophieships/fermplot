"""Reverse a curation action at most once.

A partial unique index allows one applied reversal per action, and a CHECK ties a
recorded reverser to the ``reversed`` status. The CHECK is one-directional because a
remap reversal marks its action ``reversed`` before the reprocess that precedes the
reversal row, so the reverser is absent for part of that transaction.

Revision ID: single_reversal_20261107_01
Revises: run_status_guard_20261106_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "single_reversal_20261107_01"
down_revision = "run_status_guard_20261106_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the reverser CHECK and the one-applied-reversal index."""
    op.execute(
        "ALTER TABLE curation_actions ADD CONSTRAINT chk_curation_actions_reversed_by_status "
        "CHECK (reversed_by_action_id IS NULL OR status = 'reversed')"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_curation_actions_one_applied_reversal "
        "ON curation_actions (reversed_action_id) "
        "WHERE action_type = 'reverse_action' AND status = 'applied'"
    )


def downgrade() -> None:
    """Drop the index and the CHECK."""
    op.execute("DROP INDEX uq_curation_actions_one_applied_reversal")
    op.execute(
        "ALTER TABLE curation_actions DROP CONSTRAINT chk_curation_actions_reversed_by_status"
    )
