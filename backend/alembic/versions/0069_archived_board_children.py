"""Refuse item and citation writes on an archived board.

The board guard froze an archived board's own row, but its items took caption, layout
and position updates and its citations took inserts and deletes. Every write to
``board_items`` and ``board_citations`` now reads the parent board's state under
``FOR SHARE``, which conflicts with the archive's own row update, so a child write and
an archive are serialized and the later one sees the other's outcome.

Revision ID: archived_board_kids_20261108_01
Revises: response_count_20261107_01
Create Date: 2026-11-08
"""

from alembic import op

revision = "archived_board_kids_20261108_01"
down_revision = "response_count_20261107_01"
branch_labels = None
depends_on = None

_GUARD = """
CREATE FUNCTION public.fermplot_guard_archived_board_child() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE board uuid; frozen character varying(10);
BEGIN
    IF TG_OP = 'INSERT' THEN
        board := NEW.board_id;
    ELSE
        board := OLD.board_id;
    END IF;
    SELECT state INTO frozen FROM public.boards WHERE id = board FOR SHARE;
    IF frozen = 'archived' THEN
        RAISE EXCEPTION 'board % is archived', board USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;
"""

_TRIGGERS = (
    ("trg_board_items_archived", "board_items"),
    ("trg_board_citations_archived", "board_citations"),
)


def upgrade() -> None:
    """Install the archived-parent guard on both child tables of a board."""
    op.execute(_GUARD)
    for trigger, table in _TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {trigger} BEFORE INSERT OR UPDATE OR DELETE ON {table}"
            " FOR EACH ROW EXECUTE FUNCTION fermplot_guard_archived_board_child()"
        )


def downgrade() -> None:
    """Drop the archived-parent guard; stored rows are untouched."""
    for trigger, table in _TRIGGERS:
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    op.execute("DROP FUNCTION public.fermplot_guard_archived_board_child()")
