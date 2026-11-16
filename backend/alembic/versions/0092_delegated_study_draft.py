"""Admit the study drafting scope and record the credential behind a delegated command.

``delegated_credential_scopes`` accepts ``experiments:draft`` beside the five existing
scopes. ``command_receipts`` gains ``delegated_credential_id``, null for every existing
receipt and for every command a session or service key runs. A composite foreign key to
``delegated_credentials (id, workspace_id)`` makes the shared workspace a database fact
and is ``ON DELETE RESTRICT``, because a credential is revoked and never deleted. A check
keeps the column to user principals and a partial index covers the receipts that name a
credential. No stored row changes, and alpha needs no corpus reload.

Downgrade deletes every ``experiments:draft`` grant, which narrows the credentials that
held it, then restores the five-scope check and drops the column, losing the record of
which credential ran each delegated command.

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

_SCOPES = "delegated_credential_scopes"
_SCOPE_CHECK = "chk_delegated_credential_scopes_scope"
_PREVIOUS_SCOPES = (
    "data:read",
    "experiments:read",
    "artifacts:read",
    "artifacts:draft",
    "templates:read",
)
_DRAFT_SCOPE = "experiments:draft"
_NEW_SCOPES = (*_PREVIOUS_SCOPES[:2], _DRAFT_SCOPE, *_PREVIOUS_SCOPES[2:])

_RECEIPTS = "command_receipts"
_COLUMN = "delegated_credential_id"
_FOREIGN_KEY = "command_receipts_delegated_credential_id_fkey"
_PRINCIPAL_CHECK = "chk_command_receipts_delegated_principal"
_INDEX = "idx_command_receipts_delegated_credential"


def _replace_scope_check(scopes: tuple[str, ...]) -> None:
    listed = ", ".join(f"'{scope}'" for scope in scopes)
    op.drop_constraint(_SCOPE_CHECK, _SCOPES, type_="check")
    op.create_check_constraint(_SCOPE_CHECK, _SCOPES, f"scope IN ({listed})")


def upgrade() -> None:
    """Widen the scope check and add the receipt's credential reference."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _replace_scope_check(_NEW_SCOPES)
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
    """Delete the drafting grants, narrow the scope check and drop the reference."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index(_INDEX, table_name=_RECEIPTS)
    op.drop_constraint(_PRINCIPAL_CHECK, _RECEIPTS, type_="check")
    op.drop_constraint(_FOREIGN_KEY, _RECEIPTS, type_="foreignkey")
    op.drop_column(_RECEIPTS, _COLUMN)
    op.execute(f"DELETE FROM {_SCOPES} WHERE scope = '{_DRAFT_SCOPE}'")
    _replace_scope_check(_PREVIOUS_SCOPES)
