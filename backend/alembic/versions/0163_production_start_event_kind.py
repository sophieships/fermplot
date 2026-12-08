"""Register production start as its own event kind.

Existing event classifications carry forward. Alpha needs a corpus reload to load
the new declarations and event anchors. Downgrade restores the original kind positions
and keeps the new entry at the end for run facts and specifications that name it.
"""

from alembic import op

revision = "production_start_event_20261207"
down_revision = "volumetric_gas_rate_20261207"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Route the production-start source label to its own catalog code."""
    op.execute("""
        UPDATE event_kinds SET position = position + 1
        WHERE code <> 'production_start'
            AND position > (SELECT position FROM event_kinds WHERE code = 'temperature_shift')
    """)
    op.execute("""
        INSERT INTO event_kinds (code, label, position, aliases)
        SELECT 'production_start', 'Production start', position + 1,
            ARRAY['production_start']
        FROM event_kinds WHERE code = 'temperature_shift'
        ON CONFLICT (code) DO UPDATE SET position = EXCLUDED.position
    """)
    op.execute("""
        UPDATE event_kinds SET aliases = array_remove(aliases, 'production_start')
        WHERE code = 'induction'
    """)


def downgrade() -> None:
    """Restore the previous positions and place the retained kind at the end."""
    op.execute("""
        UPDATE event_kinds SET position = position - 1
        WHERE position > (SELECT position FROM event_kinds WHERE code = 'production_start')
    """)
    op.execute("""
        UPDATE event_kinds SET position = (
            SELECT MAX(position) + 1 FROM event_kinds WHERE code <> 'production_start'
        )
        WHERE code = 'production_start'
    """)
