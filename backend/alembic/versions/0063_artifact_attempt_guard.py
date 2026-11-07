"""Hold a materialization attempt to the rules a response attempt already obeys.

A request may have one unreleased attempt at a time. An attempt's cancellation is written
once, its lease and heartbeat only move forward, and a finished attempt keeps its lease,
heartbeat and child and takes no new backend registration. The guard is a BEFORE UPDATE
trigger and the index covers unreleased rows only, so every stored row stays valid; a
request that already holds two unreleased attempts blocks the upgrade.

Revision ID: artifact_attempt_20261107_01
Revises: experiment_guard_20261107_01
Create Date: 2026-11-07
"""

import sqlalchemy as sa
from alembic import op

revision = "artifact_attempt_20261107_01"
down_revision = "experiment_guard_20261107_01"
branch_labels = None
depends_on = None

_INDEX = "uq_artifact_attempts_unreleased"
_TABLE = "artifact_materialization_attempts"

_IDENTITY = """
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'materialization attempt % is durable', OLD.id USING ERRCODE = '23514';
    END IF;
    IF ROW(NEW.id, NEW.workspace_id, NEW.request_id, NEW.attempt_number, NEW.token,
           NEW.admission_id, NEW.service_instance_id, NEW.host_boot_id,
           NEW.pid_namespace_inode,
           NEW.supervisor_pid, NEW.supervisor_start_ticks, NEW.claimed_at,
           NEW.sql_deadline_at, NEW.wall_deadline_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.workspace_id, OLD.request_id, OLD.attempt_number, OLD.token,
           OLD.admission_id, OLD.service_instance_id, OLD.host_boot_id,
           OLD.pid_namespace_inode,
           OLD.supervisor_pid, OLD.supervisor_start_ticks, OLD.claimed_at,
           OLD.sql_deadline_at, OLD.wall_deadline_at) THEN
        RAISE EXCEPTION 'materialization attempt identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.child_pid IS NOT NULL
       AND ROW(NEW.child_pid, NEW.child_start_ticks)
           IS DISTINCT FROM ROW(OLD.child_pid, OLD.child_start_ticks) THEN
        RAISE EXCEPTION 'materialization attempt % child identity is fixed', OLD.id
            USING ERRCODE = '23514';
    END IF;
"""

_CONTROL_ONCE = """
    IF OLD.cancel_requested_at IS NOT NULL
       AND NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at THEN
        RAISE EXCEPTION 'materialization attempt % cancellation is recorded once', OLD.id
            USING ERRCODE = '23514';
    END IF;
    IF NEW.lease_expires_at < OLD.lease_expires_at OR NEW.heartbeat_at < OLD.heartbeat_at THEN
        RAISE EXCEPTION 'materialization attempt % lease cannot move back', OLD.id
            USING ERRCODE = '23514';
    END IF;
"""

_RELEASED = """
    IF OLD.released_at IS NOT NULL THEN
        RAISE EXCEPTION 'materialization attempt % is released', OLD.id USING ERRCODE = '23514';
    END IF;
"""

_FINISHED = """
    IF OLD.finished_at IS NOT NULL AND (
           ROW(NEW.finished_at, NEW.terminal_reason, NEW.lease_expires_at, NEW.heartbeat_at,
               NEW.child_pid, NEW.child_start_ticks)
           IS DISTINCT FROM
           ROW(OLD.finished_at, OLD.terminal_reason, OLD.lease_expires_at, OLD.heartbeat_at,
               OLD.child_pid, OLD.child_start_ticks)
           OR (ROW(NEW.backend_pid, NEW.backend_start, NEW.backend_application_name)
               IS DISTINCT FROM
               ROW(OLD.backend_pid, OLD.backend_start, OLD.backend_application_name)
               AND NEW.backend_pid IS NOT NULL)) THEN
        RAISE EXCEPTION 'materialization attempt % is finished', OLD.id USING ERRCODE = '23514';
    END IF;
"""

_ORIGINAL_FINISHED = """
    IF OLD.finished_at IS NOT NULL
       AND ROW(NEW.finished_at, NEW.terminal_reason) IS DISTINCT FROM
           ROW(OLD.finished_at, OLD.terminal_reason) THEN
        RAISE EXCEPTION 'materialization attempt % is finished', OLD.id USING ERRCODE = '23514';
    END IF;
"""

_EXIT_ONCE = """
    IF OLD.exit_confirmed_at IS NOT NULL
       AND NEW.exit_confirmed_at IS DISTINCT FROM OLD.exit_confirmed_at THEN
        RAISE EXCEPTION 'materialization attempt % exit proof is recorded once', OLD.id
            USING ERRCODE = '23514';
    END IF;
"""


def _guard(*rules: str) -> str:
    body = "".join(rules)
    return f"""
CREATE OR REPLACE FUNCTION public.fermplot_guard_artifact_attempt() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
{body}
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    """Allow one unreleased attempt per request and replace the attempt guard."""
    op.create_index(
        _INDEX,
        _TABLE,
        ["request_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.execute(_guard(_IDENTITY, _CONTROL_ONCE, _RELEASED, _FINISHED, _EXIT_ONCE))


def downgrade() -> None:
    """Restore the artifact graph's attempt guard and drop the index."""
    op.execute(_guard(_IDENTITY, _RELEASED, _ORIGINAL_FINISHED, _EXIT_ONCE))
    op.drop_index(_INDEX, table_name=_TABLE)
