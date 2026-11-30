"""Record the unit origin of each metric mapping.

Alpha needs no corpus reload.

Revision ID: mapping_unit_origin_20261129_01
Revises: replicate_vocab_20261123_01
Create Date: 2026-11-29
"""

import sqlalchemy as sa
from alembic import op

revision = "mapping_unit_origin_20261129_01"
down_revision = "replicate_vocab_20261123_01"
branch_labels = None
depends_on = None

_WHITESPACE = (
    " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004"
    "\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)


def upgrade() -> None:
    """Backfill origins and require one for every mapping that carries a unit."""
    op.add_column("metric_mappings", sa.Column("unit_origin", sa.String(20), nullable=True))
    op.get_bind().execute(
        sa.text("""
            UPDATE metric_mappings AS m
            SET unit_origin = CASE
                WHEN m.unit_resolution = 'absent_default' THEN 'metric_default'
                WHEN m.resolution_method = 'profile' THEN 'profile'
                WHEN char_length(m.unit_symbol_raw) >= 50 THEN 'mapping'
                WHEN m.unit_id = (
                    SELECT candidate.unit_id
                    FROM (
                        SELECT id AS unit_id, symbol AS text, 0 AS precedence FROM units
                        UNION ALL
                        SELECT unit_id, alias AS text, 1 AS precedence FROM unit_aliases
                    ) candidate
                    WHERE translate(btrim(candidate.text, :whitespace), 'µ', 'μ')
                        = NULLIF(translate(btrim(m.unit_symbol_raw, :whitespace), 'µ', 'μ'), '')
                    ORDER BY candidate.precedence, candidate.text COLLATE "C"
                    LIMIT 1
                ) THEN 'header'
                ELSE 'mapping'
            END
            WHERE m.unit_id IS NOT NULL
        """),
        {"whitespace": _WHITESPACE},
    )
    op.create_check_constraint(
        "chk_metric_mappings_unit_origin",
        "metric_mappings",
        "unit_origin IN ('header', 'mapping', 'profile', 'metric_default')",
    )
    op.create_check_constraint(
        "chk_metric_mappings_unit_origin_unit",
        "metric_mappings",
        "(unit_origin IS NULL) = (unit_id IS NULL)",
    )


def downgrade() -> None:
    """Drop mapping unit provenance."""
    op.drop_column("metric_mappings", "unit_origin")
