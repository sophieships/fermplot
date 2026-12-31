"""Stage watched files with a summary and an exclusive upload credential.

Alpha needs no corpus reload. Downgrade refuses while upload grants or inbox files exist.

Revision ID: folder_inbox_20261231
Revises: treatment_comparison_20261230
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "folder_inbox_20261231"
down_revision = "treatment_comparison_20261230"
branch_labels = None
depends_on = None

_TABLE = "delegated_credential_scopes"
_CHECK = "chk_delegated_credential_scopes_scope"
_PREVIOUS = (
    "data:read",
    "experiments:read",
    "experiments:draft",
    "artifacts:read",
    "artifacts:draft",
    "templates:read",
    "export:read",
)


def _scopes(scopes: tuple[str, ...]) -> None:
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, f"scope IN {scopes}")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _scopes((*_PREVIOUS, "files:stage"))
    op.add_column("staged_source_files", sa.Column("inbox", JSONB(), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT FROM delegated_credential_scopes WHERE scope = 'files:stage')"
        )
    ):
        raise RuntimeError(
            "Cannot downgrade with folder credentials, including expired or revoked ones."
        )
    _scopes(_PREVIOUS)
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM staged_source_files WHERE inbox IS NOT NULL)")
    ):
        raise RuntimeError("Review or remove the inbox files before downgrading.")
    op.drop_column("staged_source_files", "inbox")
