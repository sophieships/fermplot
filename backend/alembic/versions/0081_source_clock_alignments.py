"""Record a declared clock alignment for an elapsed-time data source.

``source_clock_alignments`` holds at most one row per data source: the statement that the
zero of the source's elapsed time is the run's zero (``run_zero``), the principal who
declared it and when. Its key into ``data_sources`` carries the run and the workspace, so
an alignment cannot name a source of another run or workspace, and deleting the source
deletes it.

Two guards keep an alignment on a ``relative_frame`` source only. One refuses to write an
alignment for a source in any other frame; it reads the source ``FOR SHARE``, which
serializes it with a change of the source's frame. The other refuses to move an aligned
source out of ``relative_frame``.

No existing row is touched: every source starts unaligned and its phase and event windows
keep refusing. Alpha needs no corpus reload; its elapsed-time sources resolve a phase or
event window once someone declares their alignment.

Downgrade drops the table, and with it every declaration, and both guards.

Revision ID: clock_alignment_20261115_01
Revises: metric_quantity_20261115_01
Create Date: 2026-11-15
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "clock_alignment_20261115_01"
down_revision = "metric_quantity_20261115_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the alignment table and the two frame guards."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "source_clock_alignments",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("data_source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("principal_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("declared_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="source_clock_alignments_pkey"),
        sa.UniqueConstraint("data_source_id", name="uq_source_clock_alignments_data_source"),
        sa.ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="source_clock_alignments_data_source_id_fkey",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("kind IN ('run_zero')", name="chk_source_clock_alignments_kind"),
    )
    op.execute(
        """
CREATE FUNCTION public.fermplot_guard_clock_alignment_frame() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE frame character varying(32);
BEGIN
    SELECT origin_provenance INTO frame FROM public.data_sources
    WHERE id = NEW.data_source_id FOR SHARE;
    IF frame IS DISTINCT FROM 'relative_frame' THEN
        RAISE EXCEPTION 'data source % does not keep elapsed time only', NEW.data_source_id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""
    )
    op.execute(
        "CREATE TRIGGER trg_source_clock_alignments_frame"
        " BEFORE INSERT OR UPDATE ON source_clock_alignments"
        " FOR EACH ROW EXECUTE FUNCTION fermplot_guard_clock_alignment_frame()"
    )
    op.execute(
        """
CREATE FUNCTION public.fermplot_guard_aligned_source_frame() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.origin_provenance IS DISTINCT FROM 'relative_frame' AND EXISTS (
        SELECT 1 FROM public.source_clock_alignments WHERE data_source_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'data source % has a declared clock alignment', NEW.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""
    )
    op.execute(
        "CREATE TRIGGER trg_data_sources_aligned_frame"
        " BEFORE UPDATE OF origin_provenance ON data_sources"
        " FOR EACH ROW EXECUTE FUNCTION fermplot_guard_aligned_source_frame()"
    )


def downgrade() -> None:
    """Drop both guards and the table with every declaration in it."""
    op.execute("DROP TRIGGER trg_data_sources_aligned_frame ON data_sources")
    op.execute("DROP FUNCTION public.fermplot_guard_aligned_source_frame()")
    op.drop_table("source_clock_alignments")
    op.execute("DROP FUNCTION public.fermplot_guard_clock_alignment_frame()")
