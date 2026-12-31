"""Register independent controller unit roots. Alpha needs no corpus reload.

Rate activation reuses the inverse-hour root. Existing units, aliases and
conversion trees stay intact. Review the expanded catalogue before approval.
"""

from alembic import op

revision = "process_units_20261231"
down_revision = "source_preview_jobs_20261231"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
        INSERT INTO units (symbol, name, unit_type)
        SELECT * FROM (VALUES
            ('1/h', 'per hour', 'inverse_time'),
            ('N·m', 'newton metre', 'torque'),
            ('W', 'watt', 'power'),
            ('W/L', 'watts per litre', 'power_density'),
            ('mS/cm', 'millisiemens per centimetre', 'conductivity'),
            ('mV', 'millivolt', 'electric_potential'),
            ('pF/cm', 'picofarads per centimetre', 'permittivity'),
            ('NTU', 'nephelometric turbidity unit', 'turbidity')
        ) AS proposed(symbol, name, unit_type)
        WHERE NOT EXISTS (SELECT FROM units WHERE btrim(units.symbol) = proposed.symbol)
          AND NOT EXISTS (SELECT FROM unit_aliases WHERE btrim(alias) = proposed.symbol)
    """)


def downgrade() -> None:
    """Keep the units and references created after upgrade."""
