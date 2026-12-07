"""Store the catalogue scope approved by each new pilot plan registration.

Advance the epoch once so an unchanged plan can get a new immutable registration.
Alpha needs no corpus reload. Operators register and activate the reviewed plan once.
Downgrade drops derived hashes and keeps registrations and their evidence.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "pilot_catalogue_scope_20261206"
down_revision = "effects_artifacts_20261206"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add approval hashes and allow a new registration at the next epoch."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("pilot_catalogue_registrations", sa.Column("approved_catalogue", JSONB()))
    op.execute("UPDATE scientific_catalog_epoch SET revision = revision + 1 WHERE id = 1")


def downgrade() -> None:
    """Discard derived approval hashes and preserve the current epoch."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("pilot_catalogue_registrations", "approved_catalogue")
