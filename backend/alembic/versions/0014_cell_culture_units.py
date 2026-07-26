"""Add mammalian cell-culture units to the global unit catalog.

Revision ID: 0014_cell_culture_units
Revises: 0013_ingestion_snapshot_repair
"""

from alembic import op

revision = "0014_cell_culture_units"
down_revision = "0013_ingestion_snapshot_repair"
branch_labels = None
depends_on = None

# The v0.1 baseline seeded only microbial-fermentation units, so every symbol a
# mammalian process reports was unresolvable. _normalize_raw_measurement then logs
# "Unrecognized unit symbol" and leaves measurements.unit_id and
# measurements_normalized.unit_id NULL, which drops unit identity for whole metric
# families (VCD, IVCD, osmolality, qP) rather than for scattered rows.
#
# Conversion factors stay NULL, matching the baseline rows: none of these units has
# a sibling in the catalog to convert to, and inventing a base-unit family here
# would change stored values instead of restoring their provenance.
CELL_CULTURE_UNITS = (
    ("mM", "millimolar", "concentration"),
    ("10^6 cells/mL", "million cells per milliliter", "cell_density"),
    ("10^6 cell day/mL", "million cell-days per milliliter", "integrated_cell_density"),
    ("pg/cell/day", "picograms per cell per day", "specific_productivity"),
    ("mOsm/kg", "milliosmoles per kilogram", "osmolality"),
    ("cP", "centipoise", "viscosity"),
    ("um", "micrometer", "length"),
    ("AU/mL", "arbitrary units per milliliter", "activity_concentration"),
)


def upgrade() -> None:
    """Insert the cell-culture unit symbols, leaving existing rows untouched."""
    values = ", ".join(
        f"('{symbol}', '{name}', '{unit_type}')"
        for symbol, name, unit_type in CELL_CULTURE_UNITS
    )
    op.execute(
        f"""
        INSERT INTO public.units (symbol, name, unit_type)
        VALUES {values}
        ON CONFLICT (symbol) DO NOTHING;
        """
    )


def downgrade() -> None:
    """Remove the added symbols only while no measurement still references them."""
    symbols = ", ".join(f"'{symbol}'" for symbol, _, _ in CELL_CULTURE_UNITS)
    op.execute(
        f"""
        DELETE FROM public.units u
        WHERE u.symbol IN ({symbols})
          AND NOT EXISTS (
              SELECT 1 FROM public.measurements m WHERE m.unit_id = u.id
          )
          AND NOT EXISTS (
              SELECT 1 FROM public.measurements_normalized mn WHERE mn.unit_id = u.id
          )
          AND NOT EXISTS (
              SELECT 1 FROM public.metric_mappings mm WHERE mm.unit_id = u.id
          )
          AND NOT EXISTS (
              SELECT 1 FROM public.measurement_types mt WHERE mt.default_unit_id = u.id
          );
        """
    )
