"""Let an assay result say that its numeric value is a reporting bound.

``assay_results`` gains ``censoring``, text, nullable. ``left`` means the true value is
below ``value_numeric`` (``< 10.04``) and ``right`` that it is above it (``> 0.264``).
The check ``chk_assay_results_censoring`` allows only those two values, and only on a
row that holds a ``value_numeric`` and is not the projection of a curated measurement
(``measurement_id`` NULL): the measurement holds that observation's value and has no
censoring of its own. Every existing row gets NULL, an uncensored result,
so nothing is lost, no retained result goes stale and alpha needs no corpus reload.

The downgrade drops the check and the column, and with them any censoring a row held.

Revision ID: assay_censoring_20261118_01
Revises: preview_job_kind_20261119_01
Create Date: 2026-11-18
"""

import sqlalchemy as sa
from alembic import op

revision = "assay_censoring_20261118_01"
down_revision = "preview_job_kind_20261119_01"
branch_labels = None
depends_on = None

_TABLE = "assay_results"
_CHECK = "chk_assay_results_censoring"


def upgrade() -> None:
    """Add the nullable censoring column and the check tying it to a numeric value."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_TABLE, sa.Column("censoring", sa.Text(), nullable=True))
    op.create_check_constraint(
        _CHECK,
        _TABLE,
        "censoring IS NULL OR (censoring IN ('left', 'right') AND value_numeric IS NOT NULL "
        "AND measurement_id IS NULL)",
    )


def downgrade() -> None:
    """Drop the check and the column."""
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.drop_column(_TABLE, "censoring")
