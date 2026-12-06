"""Declare whether reconstructed volume counts gas exchange and evaporation.

Alpha needs no corpus reload. Backfill stored reconstructed declarations as
``not_counted``. Downgrade discards gas, evaporation and reconstructed density
declarations. Re-upgrade backfills reconstructed rows as ``not_counted`` again.
"""

import sqlalchemy as sa

from alembic import op

revision = "rebuilt_volume_gas_20261206"
down_revision = "effects_captures_20261206"
branch_labels = None
depends_on = None

_TABLE = "run_volume_sources"
_DENSITY = "chk_run_volume_sources_density_form"
_GAS = "chk_run_volume_sources_gas_and_evaporation"
_EVAPORATION = "chk_run_volume_sources_evaporation"
_DENSITY_FORMS = "AND (density_form IS NULL OR density_form IN ('series', 'value', 'constant'))"


def upgrade() -> None:
    """Backfill the accounting declaration and allow evaporation and density inputs."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_TABLE, sa.Column("gas_and_evaporation", sa.String(16)))
    op.add_column(_TABLE, sa.Column("evaporation_metric_id", sa.Uuid()))
    op.add_column(_TABLE, sa.Column("evaporation_g_per_h", sa.Float()))
    op.add_column(_TABLE, sa.Column("evaporation_source", sa.Text()))
    op.create_foreign_key(
        "run_volume_sources_evaporation_metric_id_fkey",
        _TABLE,
        "measurement_types",
        ["evaporation_metric_id"],
        ["id"],
    )
    op.execute(f"UPDATE {_TABLE} SET gas_and_evaporation = 'not_counted' WHERE source = 'reconstructed'")
    op.drop_constraint(_DENSITY, _TABLE, type_="check")
    op.create_check_constraint(
        _DENSITY,
        _TABLE,
        "(source <> 'weight_over_density' OR density_form IS NOT NULL) "
        "AND (source IN ('weight_over_density', 'reconstructed') OR density_form IS NULL) "
        + _DENSITY_FORMS,
    )
    op.create_check_constraint(
        _GAS,
        _TABLE,
        "(source = 'reconstructed') = (gas_and_evaporation IS NOT NULL) "
        "AND gas_and_evaporation IN ('counted', 'not_counted')",
    )
    op.create_check_constraint(
        _EVAPORATION,
        _TABLE,
        "(source = 'reconstructed' OR "
        "(evaporation_metric_id IS NULL AND evaporation_g_per_h IS NULL)) "
        "AND (evaporation_g_per_h IS NOT NULL) = (evaporation_source IS NOT NULL) "
        "AND (evaporation_g_per_h IS NULL OR "
        "(evaporation_metric_id IS NULL AND evaporation_g_per_h >= 0 "
        "AND evaporation_g_per_h < 'Infinity'::float8 "
        "AND length(btrim(evaporation_source)) > 0))",
    )


def downgrade() -> None:
    """Restore the original declarations and their density constraint."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        UPDATE {_TABLE}
        SET density_form = NULL, density_metric_id = NULL, density_g_per_l = NULL,
            density_start_hours = NULL, density_end_hours = NULL, density_source = NULL
        WHERE source = 'reconstructed' AND density_form IS NOT NULL
    """)
    for constraint in (_GAS, _EVAPORATION, _DENSITY):
        op.drop_constraint(constraint, _TABLE, type_="check")
    op.create_check_constraint(
        _DENSITY, _TABLE, "(source = 'weight_over_density') = (density_form IS NOT NULL) "
        + _DENSITY_FORMS,
    )
    for column in ("evaporation_source", "evaporation_g_per_h", "evaporation_metric_id", "gas_and_evaporation"):
        op.drop_column(_TABLE, column)
