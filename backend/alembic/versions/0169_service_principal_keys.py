"""Remove the credential hash from service principals.

Service principal identities, roles and memberships survive. The hashes are lost.
Alpha needs no corpus reload. Downgrade requires a database with no integration
principals because their previous hashes cannot be recovered.
"""

import sqlalchemy as sa
from alembic import op

revision = "service_principal_keys_20261208"
down_revision = "response_quantity_20261207"
branch_labels = None
depends_on = None

_TABLE = "service_principals"
_COLUMN = "api_key_hash"
_UNIQUE = "service_principals_api_key_hash_key"
_OLD_CHECK = "chk_service_principals_kind_key"
_CHECK = "chk_service_principals_kind"
_SYSTEM_ID = "30ab43e6-84bc-4da0-bab7-6747892b83bb"


def upgrade() -> None:
    """Drop the verifier and keep the reserved system identity check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(_OLD_CHECK, _TABLE, type_="check")
    op.drop_constraint(_UNIQUE, _TABLE, type_="unique")
    op.drop_column(_TABLE, _COLUMN)
    op.create_check_constraint(
        _CHECK,
        _TABLE,
        f"(id = '{_SYSTEM_ID}' AND kind = 'system') OR "
        f"(id <> '{_SYSTEM_ID}' AND kind = 'integration')",
    )


def downgrade() -> None:
    """Restore the old schema when no integration identity needs a missing hash."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE service_principals IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM service_principals WHERE kind = 'integration')")
    ):
        raise RuntimeError("Cannot downgrade with integration principals whose hashes are gone")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.String(64), nullable=True))
    op.create_unique_constraint(_UNIQUE, _TABLE, [_COLUMN])
    op.create_check_constraint(
        _OLD_CHECK,
        _TABLE,
        f"(id = '{_SYSTEM_ID}' AND kind = 'system' AND {_COLUMN} IS NULL) OR "
        f"(id <> '{_SYSTEM_ID}' AND kind = 'integration' AND {_COLUMN} IS NOT NULL)",
    )
