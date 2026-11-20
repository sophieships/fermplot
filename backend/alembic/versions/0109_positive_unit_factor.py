"""Refuse a unit conversion factor that is not positive.

``chk_units_factor_ratio`` required a positive denominator but let the numerator be zero
or negative, so a unit could hold a factor of ``0`` or ``-1``. No physical unit has one: a
negative factor reverses every ordering a conversion carries, and a zero factor maps every
value to the offset. The check now also requires a positive numerator
(docs/contracts/metric-identity.md, "Exact conversion ratio amendment (2026-09-03)").

No row changes and nothing is lost. The upgrade refuses to run while a unit holds a factor
that is not positive, and names it; a platform administrator corrects that unit first.
Every unit the baseline, the earlier revisions, rate activation and the development and
corpus loaders write has no factor or a positive one, so alpha upgrades in place, no
fingerprint or retained result changes, and alpha needs no corpus reload.

The downgrade restores the previous check, which holds every row this one allows.

Revision ID: positive_unit_factor_20261119_01
Revises: compressed_chunks_20261119_01
Create Date: 2026-11-19
"""

import sqlalchemy as sa
from alembic import op

revision = "positive_unit_factor_20261119_01"
down_revision = "compressed_chunks_20261119_01"
branch_labels = None
depends_on = None

_CHECK = "chk_units_factor_ratio"
_PAIR = "(conversion_factor_numerator IS NULL) = (conversion_factor_denominator IS NULL)"
_LOWEST_TERMS = (
    "conversion_factor_denominator > 0 "
    "AND gcd(conversion_factor_numerator, conversion_factor_denominator) = 1"
)


def _check(ratio: str) -> str:
    return f"{_PAIR} AND (conversion_factor_numerator IS NULL OR ({ratio}))"


def _refuse_factors_not_positive() -> None:
    symbols = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT symbol FROM units WHERE conversion_factor_numerator <= 0 ORDER BY symbol"
            )
        )
        .scalars()
        .all()
    )
    if symbols:
        raise RuntimeError(
            "units with a conversion factor that is not positive; give each a positive "
            f"factor before upgrading: {symbols}"
        )


def upgrade() -> None:
    """Replace the factor check with one that also requires a positive numerator."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE units IN SHARE ROW EXCLUSIVE MODE")
    _refuse_factors_not_positive()
    op.drop_constraint(_CHECK, "units", type_="check")
    op.create_check_constraint(
        _CHECK, "units", _check(f"conversion_factor_numerator > 0 AND {_LOWEST_TERMS}")
    )


def downgrade() -> None:
    """Restore the check that allowed a zero or negative numerator."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(_CHECK, "units", type_="check")
    op.create_check_constraint(_CHECK, "units", _check(_LOWEST_TERMS))
