"""The frozen schema baseline: the complete schema beta.fermplot.com ran on 2026-08-27.

Revision ID: pre_user_20260827_01
Revises:
Create Date: 2026-08-23
Frozen: 2026-08-27, git tag ``schema-baseline-pre_user_20260827_01``

This revision is immutable. It replays ``alembic/baseline/schema.sql`` (a
``pg_dump --schema-only`` of a database built at this revision, with the psql
restrict/unrestrict guards, the session ``SET`` preamble and the extension comments
removed, so nothing leaks into the connection later revisions run on)
and then ``alembic/baseline/structural_rows.sql`` (the rows every later seed runner
assumes). Nothing here reads the SQLAlchemy models, so the models can move on with
appended revisions while a fresh database still starts from exactly the schema
that was deployed. ``tests/test_schema_baseline.py`` pins both files' hashes.

Schema changes are new revision files that revise this one; see
``docs/pre-v0-1-migration-policy.md``.
"""

from pathlib import Path

from alembic import op
from sqlalchemy import Connection

revision = "pre_user_20260827_01"
down_revision = None
branch_labels = None
depends_on = None

BASELINE_ROOT = Path(__file__).resolve().parents[1] / "baseline"


def _execute_baseline_file(connection: Connection, name: str) -> None:
    sql = (BASELINE_ROOT / name).read_text()
    # The driver interpolates `%` even without parameters; the unit symbol `%` and
    # the RAISE format strings in the function bodies must reach PostgreSQL intact.
    connection.exec_driver_sql(sql.replace("%", "%%"))


def upgrade() -> None:
    """Create the frozen baseline schema and its structural rows on an empty database."""
    connection = op.get_bind()
    _execute_baseline_file(connection, "schema.sql")
    _execute_baseline_file(connection, "structural_rows.sql")


def downgrade() -> None:
    """Refuse: reversing the baseline would drop every table."""
    raise RuntimeError(
        "The frozen baseline cannot be downgraded. Restore a backup, or rebuild a "
        "disposable local database with `make dev-db-rebuild`."
    )
