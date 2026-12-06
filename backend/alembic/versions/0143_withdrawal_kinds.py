"""Classify existing sample rows as analytical withdrawals.

Alpha can upgrade in place without reloading the corpus. Downgrade keeps sample
rows and drops their withdrawal classification.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "withdrawal_kinds_20261206_01"
down_revision = "response_input_digests_20261206"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Backfill the default kind and constrain its provenance."""
    op.add_column(
        "samples",
        sa.Column("withdrawal_kind", sa.Text(), nullable=False, server_default="analytical_sample"),
    )
    op.add_column(
        "samples",
        sa.Column(
            "kind_origin",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text(
                "jsonb_build_object('kind', 'default_rule', "
                "'rule_id', 'withdrawal_kind_default', 'version', 1)"
            ),
        ),
    )
    op.create_check_constraint(
        "ck_samples_withdrawal_kind",
        "samples",
        "withdrawal_kind IN ('analytical_sample', 'partial_harvest', 'final_harvest')",
    )
    op.create_check_constraint(
        "ck_samples_kind_origin",
        "samples",
        """
        (jsonb_typeof(kind_origin) = 'object' AND CASE kind_origin->>'kind'
            WHEN 'default_rule' THEN
                withdrawal_kind = 'analytical_sample'
                AND kind_origin->>'rule_id' = 'withdrawal_kind_default'
                AND jsonb_typeof(kind_origin->'version') = 'number'
                AND kind_origin->>'version' ~ '^[1-9][0-9]*$'
                AND kind_origin - ARRAY['kind', 'rule_id', 'version'] = '{}'::jsonb
            WHEN 'person' THEN
                jsonb_typeof(kind_origin->'actor') = 'string'
                AND length(btrim(kind_origin->>'actor')) > 0
                AND jsonb_typeof(kind_origin->'at') = 'string'
                AND (kind_origin->>'at')::timestamptz IS NOT NULL
                AND kind_origin - ARRAY['kind', 'actor', 'at'] = '{}'::jsonb
            ELSE false
        END) IS TRUE
        """,
    )


def downgrade() -> None:
    """Drop classification and retain the original sample data."""
    op.drop_column("samples", "kind_origin")
    op.drop_column("samples", "withdrawal_kind")
