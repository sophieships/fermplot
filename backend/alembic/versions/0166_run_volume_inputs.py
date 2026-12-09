"""Allow density and evaporation inputs on measured and weighed run volumes.

Alpha needs a corpus reload through the slot rebuild because the upgrade refuses
existing declarations with a density at or below zero.
"""

import sqlalchemy as sa

from alembic import op

revision = "run_volume_inputs_20261208"
down_revision = "rebuild_deletions_20261208"
branch_labels = None
depends_on = None

_TABLE = "run_volume_sources"
_DENSITY = "chk_run_volume_sources_density_form"
_DENSITY_POSITIVE = "chk_run_volume_sources_density_positive"
_EVAPORATION = "chk_run_volume_sources_evaporation"
_DENSITY_VALUE_CHECK = "density_g_per_l IS NULL OR density_g_per_l > 0"
_DENSITY_CHECK = (
    "(source <> 'weight_over_density' OR density_form IS NOT NULL) "
    "AND ({allowed} OR density_form IS NULL) "
    "AND (density_form IS NULL OR density_form IN ('series', 'value', 'constant'))"
)
_EVAPORATION_CHECK = (
    "({allowed} OR (evaporation_metric_id IS NULL AND evaporation_g_per_h IS NULL)) "
    "AND (evaporation_g_per_h IS NOT NULL) = (evaporation_source IS NOT NULL) "
    "AND (evaporation_g_per_h IS NULL OR "
    "(evaporation_metric_id IS NULL AND evaporation_g_per_h >= 0 "
    "AND evaporation_g_per_h < 'Infinity'::float8 "
    "AND length(btrim(evaporation_source)) > 0))"
)


def _replace_checks(density: str, evaporation: str) -> None:
    for name, check in ((_DENSITY, density), (_EVAPORATION, evaporation)):
        op.drop_constraint(name, _TABLE, type_="check")
        op.create_check_constraint(name, _TABLE, check)


def upgrade() -> None:
    """Allow optional inputs and require positive declared density values."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    incompatible = op.get_bind().scalar(
        sa.text(f"SELECT EXISTS (SELECT 1 FROM {_TABLE} WHERE NOT ({_DENSITY_VALUE_CHECK}))")
    )
    if incompatible:
        raise RuntimeError(
            "Cannot upgrade 0166 while run volume sources declare a density at or below zero. "
            "Correct those densities or reload from the corpus before upgrading."
        )
    allowed = "source <> 'controller'"
    _replace_checks(
        _DENSITY_CHECK.format(allowed=allowed), _EVAPORATION_CHECK.format(allowed=allowed)
    )
    op.create_check_constraint(_DENSITY_POSITIVE, _TABLE, _DENSITY_VALUE_CHECK)


def downgrade() -> None:
    """Restore the previous checks when every declaration meets them."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    density = _DENSITY_CHECK.format(allowed="source IN ('weight_over_density', 'reconstructed')")
    evaporation = _EVAPORATION_CHECK.format(allowed="source = 'reconstructed'")
    incompatible = op.get_bind().scalar(
        sa.text(f"""
        SELECT EXISTS (SELECT 1 FROM {_TABLE} WHERE NOT ({density}) OR NOT ({evaporation}))
    """)
    )
    if incompatible:
        raise RuntimeError(
            "Cannot downgrade 0166 while measured volume declares a density or while "
            "measured or weight over density volume declares evaporation. "
            "Remove those inputs before downgrading."
        )
    _replace_checks(density, evaporation)
    op.drop_constraint(_DENSITY_POSITIVE, _TABLE, type_="check")
