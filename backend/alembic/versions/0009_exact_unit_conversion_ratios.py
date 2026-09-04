"""Store unit conversion factors and offsets as exact integer ratios.

Revision ID: unit_ratios_20260903_01
Revises: source_interp_20260830_01
Create Date: 2026-09-03

``units.conversion_factor`` and ``conversion_offset`` were ``numeric(15,6)``, which
cannot hold 5/9 or -160/9, so every offset-aware conversion carried a quantization
bias into the stored normalized values. Each is replaced by a ``bigint``
numerator/denominator pair in lowest terms (docs/contracts/metric-identity.md,
"Exact conversion ratio amendment (2026-09-03)").

The backfill is exact and does not reinterpret anything: a stored decimal ``d``
becomes ``d * 10^6 / 10^6`` reduced, so 0.555556 stays 0.555556, never 5/9, and a
zero factor becomes 0/1 (the API refuses to write one and the conversion service
refuses to use one, but the migration keeps what was there). ``numeric`` can hold
``NaN`` and the old API accepted it; no ratio can, so the upgrade refuses to run
while such a row exists and names it. The decimal columns are then dropped; the
ratios represent every value they held.
"""

import sqlalchemy as sa
from alembic import op

revision = "unit_ratios_20260903_01"
down_revision = "source_interp_20260830_01"
branch_labels = None
depends_on = None

_SCALE = 1_000_000
_FACTOR_CHECK = "chk_units_factor_ratio"
_OFFSET_CHECK = "chk_units_offset_ratio"


def _ratio_sql(numerator: str, denominator: str) -> str:
    """Return the CHECK expression for one ratio pair: set together, in lowest terms."""
    pair = f"({numerator} IS NULL) = ({denominator} IS NULL)"
    lowest_terms = f"{denominator} > 0 AND gcd({numerator}, {denominator}) = 1"
    return f"{pair} AND ({numerator} IS NULL OR ({lowest_terms}))"


def _refuse_nan_rows() -> None:
    symbols = (
        op.get_bind()
        .execute(
            sa.text(
                """
                SELECT symbol FROM units
                WHERE conversion_factor = 'NaN'::numeric
                   OR conversion_offset = 'NaN'::numeric
                ORDER BY symbol
                """
            )
        )
        .scalars()
        .all()
    )
    if symbols:
        raise RuntimeError(
            "units with a NaN conversion_factor or conversion_offset cannot become exact "
            f"ratios; correct or clear them before upgrading: {symbols}"
        )


def _backfill_sql(decimal_column: str, numerator: str, denominator: str, where: str) -> str:
    scaled = f"({decimal_column} * {_SCALE})::bigint"
    divisor = f"gcd({scaled}, {_SCALE}::bigint)"
    return f"""
        UPDATE units
        SET {numerator} = {scaled} / {divisor},
            {denominator} = {_SCALE}::bigint / {divisor}
        WHERE {where}
    """


def upgrade() -> None:
    """Add the ratio pairs, backfill them exactly, constrain them, drop the decimals."""
    _refuse_nan_rows()
    for column in (
        "conversion_factor_numerator",
        "conversion_factor_denominator",
        "conversion_offset_numerator",
        "conversion_offset_denominator",
    ):
        op.add_column("units", sa.Column(column, sa.BigInteger(), nullable=True))
    op.execute(
        _backfill_sql(
            "conversion_factor",
            "conversion_factor_numerator",
            "conversion_factor_denominator",
            "conversion_factor IS NOT NULL",
        )
    )
    op.execute(
        _backfill_sql(
            "conversion_offset",
            "conversion_offset_numerator",
            "conversion_offset_denominator",
            "conversion_offset IS NOT NULL",
        )
    )
    op.create_check_constraint(
        _FACTOR_CHECK,
        "units",
        _ratio_sql("conversion_factor_numerator", "conversion_factor_denominator"),
    )
    op.create_check_constraint(
        _OFFSET_CHECK,
        "units",
        _ratio_sql("conversion_offset_numerator", "conversion_offset_denominator"),
    )
    op.drop_column("units", "conversion_factor")
    op.drop_column("units", "conversion_offset")


def downgrade() -> None:
    """Restore the six-decimal columns for disposable test databases.

    Each ratio is rounded to six decimals; a ratio whose value does not fit
    ``numeric(15,6)`` makes the downgrade fail rather than store a wrong value.
    """
    op.add_column(
        "units", sa.Column("conversion_factor", sa.Numeric(15, 6), nullable=True)
    )
    op.add_column(
        "units", sa.Column("conversion_offset", sa.Numeric(15, 6), nullable=True)
    )
    op.execute(
        """
        UPDATE units
        SET conversion_factor = round(
                conversion_factor_numerator::numeric / conversion_factor_denominator, 6
            )
        WHERE conversion_factor_numerator IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE units
        SET conversion_offset = round(
                conversion_offset_numerator::numeric / conversion_offset_denominator, 6
            )
        WHERE conversion_offset_numerator IS NOT NULL
        """
    )
    op.drop_constraint(_FACTOR_CHECK, "units", type_="check")
    op.drop_constraint(_OFFSET_CHECK, "units", type_="check")
    for column in (
        "conversion_offset_denominator",
        "conversion_offset_numerator",
        "conversion_factor_denominator",
        "conversion_factor_numerator",
    ):
        op.drop_column("units", column)
