"""Index normalized catalogue fingerprints for stale-evidence reads.

Revision ID: catalogue_index_20261003_01
Revises: scientific_rates_20260919_01
Create Date: 2026-10-03
"""

import sqlalchemy as sa
from alembic import op

revision = "catalogue_index_20261003_01"
down_revision = "scientific_rates_20260919_01"
branch_labels = None
depends_on = None

_FINGERPRINT = "((norm_metadata -> 'scientific_unit_evidence') ->> 'catalogue_fingerprint')"


def upgrade() -> None:
    """Index non-null normalized catalogue fingerprints."""
    op.create_index(
        "idx_measurements_normalized_catalogue_fingerprint", "measurements_normalized",
        [sa.text(_FINGERPRINT)], postgresql_where=sa.text(f"{_FINGERPRINT} IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop the normalized catalogue fingerprint index."""
    op.drop_index("idx_measurements_normalized_catalogue_fingerprint",
                  table_name="measurements_normalized")
