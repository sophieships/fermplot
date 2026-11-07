"""Hold one pending access request per address and keep each approval's replay key.

The partial unique index is on ``lower(btrim(email))``, the address as
``normalize_email`` stores it, where ``status = 'pending'``. Before it is built, every
pending request with a newer pending request for the same address (by ``created_at``,
then ``id``) is declined with ``decided_at`` set and no decider, so the newest stays
pending. A decline the migration makes has no audit row.

``approval_idempotency_key`` and ``approval_request_hash`` record the client key an
approval was sent with and the request it covered; ``invite_expires_at`` is when the
approval's invite stops being accepted. They are set together on approval, so the same
key replays the same answer. Existing approved rows keep them NULL and replay nothing.

Downgrade drops the index, the check and the columns. Declined duplicates stay declined.

Revision ID: access_pending_20261107_01
Revises: session_revocation_20261107_01
Create Date: 2026-11-07
"""

import sqlalchemy as sa
from alembic import op

revision = "access_pending_20261107_01"
down_revision = "session_revocation_20261107_01"
branch_labels = None
depends_on = None

_INDEX = "uq_access_requests_pending_email"
_CHECK = "chk_access_requests_approval_key"


def upgrade() -> None:
    """Decline older duplicates, then build the index and add the approval columns."""
    op.execute(
        """
        UPDATE access_requests AS older
        SET status = 'declined', decided_at = CURRENT_TIMESTAMP
        WHERE older.status = 'pending'
          AND EXISTS (
            SELECT 1 FROM access_requests AS newer
            WHERE newer.status = 'pending'
              AND lower(btrim(newer.email)) = lower(btrim(older.email))
              AND (newer.created_at, newer.id) > (older.created_at, older.id)
          )
        """
    )
    op.create_index(
        _INDEX,
        "access_requests",
        [sa.text("lower(btrim(email))")],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.add_column(
        "access_requests", sa.Column("approval_idempotency_key", sa.String(128), nullable=True)
    )
    op.add_column(
        "access_requests", sa.Column("approval_request_hash", sa.String(64), nullable=True)
    )
    op.add_column(
        "access_requests",
        sa.Column("invite_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        _CHECK,
        "access_requests",
        "(approval_idempotency_key IS NULL) = (approval_request_hash IS NULL) "
        "AND (approval_idempotency_key IS NULL OR status = 'approved')",
    )


def downgrade() -> None:
    """Drop the check, the columns and the index; declined duplicates stay declined."""
    op.drop_constraint(_CHECK, "access_requests", type_="check")
    op.drop_column("access_requests", "invite_expires_at")
    op.drop_column("access_requests", "approval_request_hash")
    op.drop_column("access_requests", "approval_idempotency_key")
    op.drop_index(_INDEX, table_name="access_requests")
