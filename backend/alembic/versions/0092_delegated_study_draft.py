"""Record the credential behind a delegated command.

``command_receipts`` gains ``delegated_credential_id``, null for every existing receipt
and for every command a session or service key runs. A composite foreign key to
``delegated_credentials (id, workspace_id)`` makes the shared workspace a database fact
and is ``ON DELETE RESTRICT``, because a credential is revoked and never deleted. A check
keeps the column to user principals and a partial index covers the receipts that name a
credential. No stored row changes, and alpha needs no corpus reload.

Downgrade drops the column, losing the record of which credential ran each delegated
command.

Revision ID: study_draft_scope_20261116_01
Revises: response_scale_20261116_01
Create Date: 2026-11-16
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "study_draft_scope_20261116_01"
down_revision = "response_scale_20261116_01"
branch_labels = None
depends_on = None

_RECEIPTS = "command_receipts"
_COLUMN = "delegated_credential_id"
_FOREIGN_KEY = "command_receipts_delegated_credential_id_fkey"
_PRINCIPAL_CHECK = "chk_command_receipts_delegated_principal"
_INDEX = "idx_command_receipts_delegated_credential"


def upgrade() -> None:
    """Add the receipt's credential reference."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_RECEIPTS, sa.Column(_COLUMN, postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        _FOREIGN_KEY,
        _RECEIPTS,
        "delegated_credentials",
        [_COLUMN, "workspace_id"],
        ["id", "workspace_id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        _PRINCIPAL_CHECK, _RECEIPTS, f"{_COLUMN} IS NULL OR principal_type = 'user'"
    )
    op.create_index(
        _INDEX, _RECEIPTS, [_COLUMN], postgresql_where=sa.text(f"{_COLUMN} IS NOT NULL")
    )


def downgrade() -> None:
    """Drop the receipt's credential reference."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index(_INDEX, table_name=_RECEIPTS)
    op.drop_constraint(_PRINCIPAL_CHECK, _RECEIPTS, type_="check")
    op.drop_constraint(_FOREIGN_KEY, _RECEIPTS, type_="foreignkey")
    op.drop_column(_RECEIPTS, _COLUMN)
