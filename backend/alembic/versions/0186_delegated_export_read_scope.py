"""Admit the opt-in ``export:read`` delegated credential scope.

``delegated_credential_scopes`` accepts ``export:read`` beside the six existing
scopes. No stored row changes, and alpha needs no corpus reload.

Downgrade deletes every ``export:read`` grant, narrowing credentials that held it,
then restores the six-scope check constraint.

Revision ID: export_read_scope_20261228
Revises: superseded_snapshots_20261228
Create Date: 2026-12-28
"""

from alembic import op

revision = "export_read_scope_20261228"
down_revision = "superseded_snapshots_20261228"
branch_labels = None
depends_on = None

_SCOPES = "delegated_credential_scopes"
_SCOPE_CHECK = "chk_delegated_credential_scopes_scope"
_PREVIOUS_SCOPES = (
    "data:read",
    "experiments:read",
    "experiments:draft",
    "artifacts:read",
    "artifacts:draft",
    "templates:read",
)
_EXPORT_SCOPE = "export:read"
_NEW_SCOPES = (*_PREVIOUS_SCOPES, _EXPORT_SCOPE)


def _replace_scope_check(scopes: tuple[str, ...]) -> None:
    listed = ", ".join(f"'{scope}'" for scope in scopes)
    op.drop_constraint(_SCOPE_CHECK, _SCOPES, type_="check")
    op.create_check_constraint(_SCOPE_CHECK, _SCOPES, f"scope IN ({listed})")


def upgrade() -> None:
    """Widen the delegated scope check to admit ``export:read``."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _replace_scope_check(_NEW_SCOPES)


def downgrade() -> None:
    """Delete ``export:read`` grants and restore the six-scope check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DELETE FROM {_SCOPES} WHERE scope = '{_EXPORT_SCOPE}'")
    _replace_scope_check(_PREVIOUS_SCOPES)
