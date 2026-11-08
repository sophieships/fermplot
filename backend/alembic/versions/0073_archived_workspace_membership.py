"""Refuse an active membership in a workspace that is not active.

Corpus replacement archives a workspace, and nothing stopped a later grant from adding
or reactivating a member there. Every write that leaves a membership active now reads
its workspace's status under ``FOR SHARE``, which conflicts with the archive's own row
update, so a grant and an archive are serialized. Deactivating a membership in any
workspace stays allowed, and stored rows are not checked.

Revision ID: archived_ws_member_20261108_01
Revises: guard_allowlists_20261108_01
Create Date: 2026-11-08
"""

from alembic import op

revision = "archived_ws_member_20261108_01"
down_revision = "guard_allowlists_20261108_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Install the active-workspace guard on memberships."""
    op.execute(
        """
CREATE FUNCTION public.fermplot_guard_membership_workspace_status() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE lifecycle character varying(20);
BEGIN
    IF NEW.is_active THEN
        SELECT status INTO lifecycle FROM public.workspaces WHERE id = NEW.workspace_id FOR SHARE;
        IF lifecycle <> 'active' THEN
            RAISE EXCEPTION 'workspace % is not active', NEW.workspace_id USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""
    )
    op.execute(
        "CREATE TRIGGER trg_workspace_memberships_active_workspace"
        " BEFORE INSERT OR UPDATE ON workspace_memberships"
        " FOR EACH ROW EXECUTE FUNCTION fermplot_guard_membership_workspace_status()"
    )


def downgrade() -> None:
    """Drop the active-workspace guard; stored rows are untouched."""
    op.execute("DROP TRIGGER trg_workspace_memberships_active_workspace ON workspace_memberships")
    op.execute("DROP FUNCTION public.fermplot_guard_membership_workspace_status()")
