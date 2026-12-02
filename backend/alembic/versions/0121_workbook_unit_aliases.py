"""Add the unit aliases used by the bundled Infors and DASGIP workbook profiles.

Alpha needs no corpus reload. The aliases allow future reads to resolve the workbook
headers using existing units. Conflicting spellings prevent upgrade. Downgrade removes
the aliases this revision inserted.

Revision ID: workbook_aliases_20261130_01
Revises: ingestion_job_kind_20261122_01
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

revision = "workbook_aliases_20261130_01"
down_revision = "ingestion_job_kind_20261122_01"
branch_labels = None
depends_on = None

_ALIASES = (
    ("rpm", "RPM", "6c9a4f8b-d2f6-46bc-a02c-21c2b850ae40"),
    ("Celsius", "C", "ec49e32b-1757-49a7-be8f-131ce4d03a9c"),
    ("%DO", "%", "11638383-3edc-48e2-9a67-8490ac15191b"),
)


def upgrade() -> None:
    """Resolve the workbook spellings, preserving matching catalog aliases."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    bind = op.get_bind()
    units = {
        row.symbol: row.id
        for row in bind.execute(sa.text("SELECT symbol, id FROM units ORDER BY symbol"))
    }
    aliases = bind.execute(sa.text("SELECT alias, unit_id FROM unit_aliases ORDER BY alias")).all()
    for alias, symbol, alias_id in _ALIASES:
        unit_id = units.get(symbol)
        if unit_id is None:
            raise RuntimeError(f"The catalog has no {symbol!r} unit for alias {alias!r}")
        for existing in units:
            if existing.strip() == alias:
                raise RuntimeError(f"Unit {existing!r} already claims the {alias!r} spelling")
        claims = [row for row in aliases if row.alias.strip() == alias]
        for row in claims:
            if row.unit_id != unit_id:
                raise RuntimeError(f"Alias {row.alias!r} already names another unit")
        if not claims:
            bind.execute(
                sa.text(
                    "INSERT INTO unit_aliases (id, unit_id, alias) "
                    "VALUES (CAST(:id AS uuid), :unit_id, :alias)"
                ),
                {"id": alias_id, "unit_id": unit_id, "alias": alias},
            )


def downgrade() -> None:
    """Remove only the aliases inserted by this revision."""
    op.get_bind().execute(
        sa.text("DELETE FROM unit_aliases WHERE id = CAST(:id AS uuid)"),
        [{"id": alias_id} for _, _, alias_id in _ALIASES],
    )
