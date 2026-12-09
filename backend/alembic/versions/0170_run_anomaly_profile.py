"""Discard anomaly profiles from run metadata.

Alpha needs a corpus reload through the slot rebuild. Downgrade restores an empty
profile on synthetic runs.
"""

from alembic import op

revision = "run_anomaly_profile_20261209"
down_revision = "service_principal_keys_20261208"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Remove the profile key from run metadata."""
    op.execute(
        "UPDATE runs SET metadata = metadata - 'anomaly_profile' "
        "WHERE jsonb_typeof(metadata) = 'object' AND metadata ? 'anomaly_profile'"
    )


def downgrade() -> None:
    """Restore the empty profile key for synthetic runs."""
    op.execute(
        """UPDATE runs SET metadata = metadata || '{"anomaly_profile": null}'::jsonb
        WHERE metadata @> '{"synthetic": true}'::jsonb AND NOT metadata ? 'anomaly_profile'"""
    )
