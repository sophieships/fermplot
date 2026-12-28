"""Allow ``export`` in the audit log action check constraint.

Alpha needs no corpus reload. Downgrade refuses while any ``export`` audit row exists.

Revision ID: audit_export_action_20261228
Revises: confirmations_20261221
"""

import sqlalchemy as sa
from alembic import op

revision = "audit_export_action_20261228"
down_revision = "confirmations_20261221"
branch_labels = None
depends_on = None

_PREVIOUS_ACTIONS = "'create', 'update', 'delete', 'review', 'upload', 'ingest', 'verify', 'refuse'"
_CURRENT_ACTIONS = f"{_PREVIOUS_ACTIONS}, 'export'"


def upgrade() -> None:
    """Add ``export`` to ``audit_logs_action_check``."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("audit_logs_action_check", "audit_logs", type_="check")
    op.create_check_constraint(
        "audit_logs_action_check", "audit_logs", f"action IN ({_CURRENT_ACTIONS})"
    )


def downgrade() -> None:
    """Restore ``audit_logs_action_check`` when no ``export`` audit row exists."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM audit_logs WHERE action = 'export')")):
        raise RuntimeError("Export audit rows cannot be represented by the previous schema.")
    op.drop_constraint("audit_logs_action_check", "audit_logs", type_="check")
    op.create_check_constraint(
        "audit_logs_action_check", "audit_logs", f"action IN ({_PREVIOUS_ACTIONS})"
    )
