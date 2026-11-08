"""Refuse a queued response job or materialization request that carries a cancel marker.

No claim and no ``make stuck-states`` finder selects a queued row whose
``cancel_requested_at`` is set, so such a row would wait forever. Every writer already
finishes a queued row it cancels and routes a cancel-requested row whose attempt ends to
``cancelled``. Each CHECK is added ``NOT VALID`` and then validated over the stored rows,
so a stored row that breaks it stops the upgrade rather than being corrected.

Revision ID: queued_cancel_20261108_01
Revises: terminal_guards_20261108_01
Create Date: 2026-11-08
"""

from alembic import op

revision = "queued_cancel_20261108_01"
down_revision = "terminal_guards_20261108_01"
branch_labels = None
depends_on = None

_CHECKS = (
    ("response_jobs", "chk_response_jobs_queued_uncancelled"),
    ("artifact_materialization_requests", "chk_artifact_requests_queued_uncancelled"),
)


def upgrade() -> None:
    """Add and validate the queued-row CHECK on both tables."""
    for table, name in _CHECKS:
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} "
            "CHECK (state <> 'queued' OR cancel_requested_at IS NULL) NOT VALID"
        )
        op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def downgrade() -> None:
    """Drop both CHECKs."""
    for table, name in reversed(_CHECKS):
        op.drop_constraint(name, table, type_="check")
