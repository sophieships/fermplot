"""Give every data source a kind, so reprocess can tell assay files from time series.

Revision ID: source_kind_20260830_01
Revises: no_inf_measurements_20260830_01
Create Date: 2026-08-30

``file_kind`` was a request-only form field: it chose which job the upload endpoint
queued and was then forgotten, because ``data_sources`` had nowhere to keep it
(``source_type`` is ``csv_upload`` for both kinds). Reprocess therefore had nothing
to dispatch on and always ran the time-series pipeline, which parses an assay file
into zero rows, reports success, and supersedes the generation that still owns the
samples and assay results (#644). A discriminator on the row is what lets every
reprocess entry point refuse the wrong pipeline.

The backfill reads the only surviving record of the choice, ``file_kind`` in the
linked upload's metadata. A source with no uploaded file, or an upload whose
metadata predates that key, is a time-series source: assay ingestion has only ever
been reachable by passing ``file_kind=assay`` on the upload, which writes the key.

``DEFAULT 'timeseries'`` stays on the column after the backfill. It is what makes
the column NOT NULL safe for writers that predate it, and it matches the endpoint
default, so the column and the form agree on what an unstated kind means.

The downgrade exists for disposable migration tests. A durable database is
recovered from backup rather than rolled back through schema history.
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "source_kind_20260830_01"
down_revision = "no_inf_measurements_20260830_01"
branch_labels = None
depends_on = None

# Alembic configures this logger, so the backfill count lands in the migration output.
logger = logging.getLogger("alembic.runtime.migration")

_CONSTRAINT = "chk_data_sources_source_kind"
# Mirrored by DataSourceKind and the model's CheckConstraint in app/models/domain.py.
_KINDS = ("timeseries", "assay")


def upgrade() -> None:
    """Add the kind column, recover each row's kind from its upload, then constrain it."""
    op.add_column(
        "data_sources",
        sa.Column(
            "source_kind",
            sa.Text(),
            nullable=False,
            server_default="timeseries",
        ),
    )
    result = op.get_bind().exec_driver_sql(
        """
        UPDATE data_sources
        SET source_kind = 'assay'
        FROM uploaded_files
        WHERE data_sources.uploaded_file_id = uploaded_files.id
          AND uploaded_files.upload_metadata->>'file_kind' = 'assay'
        """
    )
    if result.rowcount:
        logger.warning("Marked %s data source(s) as assay sources", result.rowcount)

    op.create_check_constraint(
        _CONSTRAINT,
        "data_sources",
        "source_kind IN (%s)" % ", ".join(f"'{kind}'" for kind in _KINDS),
    )


def downgrade() -> None:
    """Drop the discriminator only when rebuilding a disposable test database."""
    op.drop_constraint(_CONSTRAINT, "data_sources", type_="check")
    op.drop_column("data_sources", "source_kind")
