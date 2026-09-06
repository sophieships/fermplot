"""Let a released preview surrender its payload exactly once.

Revision ID: preview_delivery_20260906_01
Revises: preview_control_20260905_01
Create Date: 2026-09-06

0026's guard refused every update to a released preview, but occupancy is released as soon
as the child's exit and its backend's absence are proven, which is before the caller has
been handed anything. Delivery then had to clear the payload on that released row and was
refused, so every successful preview failed. Releasing occupancy on physical proof is the
behaviour worth keeping, so the guard instead admits the one mutation delivery needs:
taking the payload. Nothing else about a released preview may change, and a payload can
never come back once taken, so it is delivered at most once.

Only the trigger function is replaced. No table, column, constraint or row changes.
"""

from alembic import op

revision = "preview_delivery_20260906_01"
down_revision = "preview_control_20260905_01"
branch_labels = None
depends_on = None

_UNCHANGED_ON_RELEASE = """
ROW(NEW.finished_at, NEW.terminal_reason, NEW.released_at, NEW.exit_confirmed_at,
    NEW.cancel_requested_at, NEW.backend_pid, NEW.backend_start,
    NEW.backend_application_name, NEW.child_pid, NEW.child_start_ticks)
IS NOT DISTINCT FROM
ROW(OLD.finished_at, OLD.terminal_reason, OLD.released_at, OLD.exit_confirmed_at,
    OLD.cancel_requested_at, OLD.backend_pid, OLD.backend_start,
    OLD.backend_application_name, OLD.child_pid, OLD.child_start_ticks)
"""

_IDENTITY = """
    IF ROW(NEW.id, NEW.admission_id, NEW.workspace_id, NEW.principal_id, NEW.principal_type,
           NEW.actor_name, NEW.credential_kind, NEW.session_id, NEW.credential_expires_at,
           NEW.api_key_fingerprint, NEW.experiment_id, NEW.run_id, NEW.token, NEW.request,
           NEW.request_digest, NEW.spec_digest, NEW.plan_registration_id, NEW.deadline_at,
           NEW.created_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.admission_id, OLD.workspace_id, OLD.principal_id, OLD.principal_type,
           OLD.actor_name, OLD.credential_kind, OLD.session_id, OLD.credential_expires_at,
           OLD.api_key_fingerprint, OLD.experiment_id, OLD.run_id, OLD.token, OLD.request,
           OLD.request_digest, OLD.spec_digest, OLD.plan_registration_id, OLD.deadline_at,
           OLD.created_at)
       OR (OLD.claimed_at IS NOT NULL
           AND ROW(NEW.claimed_at, NEW.service_instance_id, NEW.host_boot_id,
                   NEW.pid_namespace_inode, NEW.supervisor_pid, NEW.supervisor_start_ticks)
           IS DISTINCT FROM
           ROW(OLD.claimed_at, OLD.service_instance_id, OLD.host_boot_id,
               OLD.pid_namespace_inode, OLD.supervisor_pid, OLD.supervisor_start_ticks))
       OR (OLD.child_pid IS NOT NULL AND ROW(NEW.child_pid, NEW.child_start_ticks)
           IS DISTINCT FROM ROW(OLD.child_pid, OLD.child_start_ticks))
       OR (OLD.cancel_requested_at IS NOT NULL
           AND NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at)
       OR (OLD.exit_confirmed_at IS NOT NULL
           AND NEW.exit_confirmed_at IS DISTINCT FROM OLD.exit_confirmed_at) THEN
        RAISE EXCEPTION 'scientific preview identity is immutable' USING ERRCODE = '23514';
    END IF;
"""

_FINISHED = """
    IF OLD.finished_at IS NOT NULL AND (
           ROW(NEW.finished_at, NEW.terminal_reason, NEW.child_pid, NEW.child_start_ticks)
           IS DISTINCT FROM
           ROW(OLD.finished_at, OLD.terminal_reason, OLD.child_pid, OLD.child_start_ticks)
           OR (NEW.payload IS NOT NULL AND OLD.payload IS NULL)
           OR (ROW(NEW.backend_pid, NEW.backend_start, NEW.backend_application_name)
               IS DISTINCT FROM
               ROW(OLD.backend_pid, OLD.backend_start, OLD.backend_application_name)
               AND NEW.backend_pid IS NOT NULL)) THEN
        RAISE EXCEPTION 'scientific preview % is finished', OLD.id USING ERRCODE = '23514';
    END IF;
"""

_DELIVERY_GUARD = f"""
CREATE OR REPLACE FUNCTION public.fermplot_guard_scientific_preview_attempt() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
{_IDENTITY}
    IF OLD.released_at IS NOT NULL AND NOT (
           OLD.payload IS NOT NULL AND NEW.payload IS NULL AND NEW.payload_bytes IS NULL
           AND {_UNCHANGED_ON_RELEASE}) THEN
        RAISE EXCEPTION 'scientific preview % is released', OLD.id USING ERRCODE = '23514';
    END IF;
{_FINISHED}
    RETURN NEW;
END $$;
"""

_ORIGINAL_GUARD = f"""
CREATE OR REPLACE FUNCTION public.fermplot_guard_scientific_preview_attempt() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
{_IDENTITY}
    IF OLD.released_at IS NOT NULL THEN
        RAISE EXCEPTION 'scientific preview % is released', OLD.id USING ERRCODE = '23514';
    END IF;
{_FINISHED}
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    """Admit the single payload-clearing update a released preview's delivery performs."""
    op.execute(_DELIVERY_GUARD)


def downgrade() -> None:
    """Restore 0026's guard, under which a successful preview cannot be delivered."""
    op.execute(_ORIGINAL_GUARD)
