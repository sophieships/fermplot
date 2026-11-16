"""Declare the scale a study response's effects model is fitted on.

``experiment_response_definitions`` gains ``analysis_scale``, text, not null, default
``raw``, with a check allowing ``raw`` and ``log``. Every existing response becomes
``raw``, the scale the effects read fitted every response on before this revision. The
scale is not part of the scientific spec, so no spec version, retained result or job goes
stale, and alpha needs no corpus reload.

Downgrade drops the column and its check, losing any ``log`` declaration.

Revision ID: response_scale_20261116_01
Revises: staged_fingerprints_20261116_01
Create Date: 2026-11-16
"""

import sqlalchemy as sa
from alembic import op

revision = "response_scale_20261116_01"
down_revision = "staged_fingerprints_20261116_01"
branch_labels = None
depends_on = None

_TABLE = "experiment_response_definitions"
_CHECK = "chk_experiment_response_definitions_analysis_scale"


def upgrade() -> None:
    """Add the scale column, raw for every existing response, and its check."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        _TABLE,
        sa.Column("analysis_scale", sa.Text(), nullable=False, server_default=sa.text("'raw'")),
    )
    op.create_check_constraint(_CHECK, _TABLE, "analysis_scale IN ('raw', 'log')")


def downgrade() -> None:
    """Drop the check and the column."""
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.drop_column(_TABLE, "analysis_scale")
