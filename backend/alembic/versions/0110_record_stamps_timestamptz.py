"""Store the sample, assay result and process phase record stamps as ``timestamptz``.

``created_at`` and ``updated_at`` on ``samples``, ``assay_results`` and ``process_phases``
were ``timestamp without time zone``. ``CURRENT_TIMESTAMP`` filled them with the wall time
of the writer's session zone, so a stamp named an instant only while every session ran in
UTC. Each column becomes ``timestamp with time zone`` and each stored value is read as
UTC (``USING col AT TIME ZONE 'UTC'``), whatever the migrating session's zone: alpha's
server and session zones are UTC (read 2026-10-22), so every existing row keeps the
instant it was written at. The server defaults stay ``CURRENT_TIMESTAMP``
(docs/contracts/conventions.md, "Timestamp column defaults").

Each ``ALTER TABLE`` rewrites its table and holds an ACCESS EXCLUSIVE lock on it until the
migration commits. On alpha's row counts (read 2026-11-22: 4,240 samples, 22,745 assay
results of 27 MB, 511 process phases) the three rewrites took about 0.3 s on the test
server. No other row changes, no fingerprint or retained result changes, an API answer
read in a UTC session is unchanged, and alpha needs no corpus reload.

The downgrade turns each stamp back into its UTC wall time.

Revision ID: record_stamps_tz_20261122_01
Revises: positive_unit_factor_20261119_01
Create Date: 2026-11-22
"""

from alembic import op

revision = "record_stamps_tz_20261122_01"
down_revision = "positive_unit_factor_20261119_01"
branch_labels = None
depends_on = None

_TABLES = ("samples", "assay_results", "process_phases")


def _retype(table: str, column_type: str) -> None:
    op.execute(
        f"ALTER TABLE {table} "
        + ", ".join(
            f"ALTER COLUMN {column} TYPE {column_type} USING {column} AT TIME ZONE 'UTC'"
            for column in ("created_at", "updated_at")
        )
    )


def upgrade() -> None:
    """Read each naive stamp as UTC and store it with its time zone."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in _TABLES:
        _retype(table, "timestamp with time zone")


def downgrade() -> None:
    """Store each stamp as its naive UTC wall time."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in _TABLES:
        _retype(table, "timestamp without time zone")
