"""Refuse an ingestion job or uploaded file status move that the ingestion contract does not list.

Each trigger fires only when the status changes, so every existing row stays valid and
an update that leaves the status alone is never judged. The vocabulary CHECKs stay, and
``trg_ingestion_jobs_lease_requires_running`` still judges the lease at commit.

Revision ID: ingest_status_guard_20261107_01
Revises: mapping_unit_check_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "ingest_status_guard_20261107_01"
down_revision = "mapping_unit_check_20261107_01"
branch_labels = None
depends_on = None

_INGESTION_JOB = (
    ("pending", "running"),
    ("failed", "running"),
    ("running", "completed"),
    ("running", "failed"),
    ("running", "superseded"),
    ("running", "pending"),
    ("running", "dead_letter"),
    ("failed", "dead_letter"),
    ("failed", "pending"),
    ("dead_letter", "pending"),
    ("completed", "superseded"),
    ("dead_letter", "superseded"),
    ("failed", "superseded"),
)

_UPLOADED_FILE = (
    ("processing", "completed"),
    ("processing", "failed"),
    ("failed", "completed"),
    ("failed", "processing"),
)

_GUARDS = (
    ("ingestion_jobs", "ingestion job", "fermplot_guard_ingestion_job_status", _INGESTION_JOB),
    ("uploaded_files", "uploaded file", "fermplot_guard_uploaded_file_status", _UPLOADED_FILE),
)


def upgrade() -> None:
    """Create each guard function and bind it to status changes on its table."""
    for table, noun, function, allowed in _GUARDS:
        pairs = ",\n                ".join(f"('{source}', '{target}')" for source, target in allowed)
        op.execute(
            f"""
            CREATE FUNCTION public.{function}() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                IF (OLD.status, NEW.status) NOT IN (
                    {pairs}
                ) THEN
                    RAISE EXCEPTION '{noun} % cannot move from % to %', OLD.id, OLD.status,
                        NEW.status USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END
            $$;

            CREATE TRIGGER {table}_guard_status
            BEFORE UPDATE OF status ON {table}
            FOR EACH ROW
            WHEN (OLD.status IS DISTINCT FROM NEW.status)
            EXECUTE FUNCTION {function}();
            """
        )


def downgrade() -> None:
    """Drop each trigger and its function."""
    for table, _noun, function, _allowed in reversed(_GUARDS):
        op.execute(f"DROP TRIGGER {table}_guard_status ON {table}")
        op.execute(f"DROP FUNCTION public.{function}()")
