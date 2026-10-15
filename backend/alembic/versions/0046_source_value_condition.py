"""Record the source value condition on raw and normalized measurements.

Both tables hold millions of rows on alpha. The column is added with a constant default,
which PostgreSQL records in the catalogue without rewriting the table; the backfill then
writes only the rows whose value is null, which is all a stored row can say about its
source: a value is `finite`, its absence is `blank`. The checks are added in one
statement per table so each table is scanned once to validate them.

A downgrade drops the column and its checks. It refuses while any row records a
condition other than `finite` or `blank`, because the stored value alone cannot say
again which unavailable token the source reported.

Revision ID: value_condition_20261015_01
Revises: source_fp_index_20261014_01
Create Date: 2026-10-15
"""

import sqlalchemy as sa
from alembic import op

revision = "value_condition_20261015_01"
down_revision = "source_fp_index_20261014_01"
branch_labels = None
depends_on = None

_TABLES = ("measurements_raw", "measurements_normalized")
_CONDITIONS = "'finite', 'nan', 'pos_inf', 'neg_inf', 'blank', 'invalid_lexical'"


def upgrade() -> None:
    """Add the column, mark null values blank, then validate both checks in one scan."""
    for table in _TABLES:
        op.execute(
            f"ALTER TABLE {table} "
            "ADD COLUMN value_condition varchar(20) NOT NULL DEFAULT 'finite'"
        )
        op.execute(f"UPDATE {table} SET value_condition = 'blank' WHERE value_numeric IS NULL")
        op.execute(
            f"ALTER TABLE {table} "
            f"ADD CONSTRAINT chk_{table}_value_condition "
            f"CHECK (value_condition IN ({_CONDITIONS})), "
            f"ADD CONSTRAINT chk_{table}_value_condition_numeric "
            "CHECK ((value_condition = 'finite') = (value_numeric IS NOT NULL))"
        )


def downgrade() -> None:
    """Drop the column unless a row records an unavailable token the value cannot hold."""
    connection = op.get_bind()
    for table in _TABLES:
        retained = connection.execute(
            sa.text(
                f"SELECT count(*) FROM {table} "
                "WHERE value_condition NOT IN ('finite', 'blank')"
            )
        ).scalar_one()
        if retained:
            raise RuntimeError(
                f"{table} holds {retained} row(s) with an unavailable source condition; "
                "restore the pre-upgrade backup instead of downgrading"
            )
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN value_condition")
