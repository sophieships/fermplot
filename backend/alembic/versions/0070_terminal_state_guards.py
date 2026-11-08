"""Hold revoked sessions, terminal curation actions and decided access requests.

Each table gains a ``BEFORE UPDATE`` guard. A revoked session's ``revoked_at`` and
``revoked_reason`` never change. A curation action leaves ``applied`` only for
``reversed``, and its reverser, once recorded, never changes; recording it after the
status, as a remap reversal does, stays allowed. A decided access request is never
undecided. The revision only adds triggers, so every stored row stays valid.

Revision ID: terminal_guards_20261108_01
Revises: archived_board_kids_20261108_01
Create Date: 2026-11-08
"""

from alembic import op

revision = "terminal_guards_20261108_01"
down_revision = "archived_board_kids_20261108_01"
branch_labels = None
depends_on = None

_GUARDS = """
CREATE FUNCTION public.fermplot_guard_user_session_revocation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.revoked_at, NEW.revoked_reason) IS DISTINCT FROM
       ROW(OLD.revoked_at, OLD.revoked_reason) THEN
        RAISE EXCEPTION 'user session % is revoked', OLD.id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER trg_user_sessions_revocation_guard
BEFORE UPDATE OF revoked_at, revoked_reason ON user_sessions
FOR EACH ROW WHEN (OLD.revoked_at IS NOT NULL)
EXECUTE FUNCTION public.fermplot_guard_user_session_revocation();

CREATE FUNCTION public.fermplot_guard_curation_action_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (OLD.status::text, NEW.status::text) IN (
        ('applied', 'failed'),
        ('reversed', 'applied'),
        ('reversed', 'failed'),
        ('failed', 'applied'),
        ('failed', 'reversed')
    ) THEN
        RAISE EXCEPTION 'curation action % cannot move from % to %', OLD.id, OLD.status,
            NEW.status USING ERRCODE = '23514';
    END IF;
    IF OLD.reversed_by_action_id IS NOT NULL
       AND NEW.reversed_by_action_id IS DISTINCT FROM OLD.reversed_by_action_id THEN
        RAISE EXCEPTION 'curation action % keeps its reverser', OLD.id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER trg_curation_actions_status_guard
BEFORE UPDATE OF status, reversed_by_action_id ON curation_actions
FOR EACH ROW
WHEN (OLD.status IS DISTINCT FROM NEW.status
      OR OLD.reversed_by_action_id IS DISTINCT FROM NEW.reversed_by_action_id)
EXECUTE FUNCTION public.fermplot_guard_curation_action_status();

CREATE FUNCTION public.fermplot_guard_access_request_decision() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (OLD.status::text, NEW.status::text) IN (
        ('approved', 'pending'),
        ('approved', 'declined'),
        ('declined', 'pending'),
        ('declined', 'approved')
    ) THEN
        RAISE EXCEPTION 'access request % is already %', OLD.id, OLD.status
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER trg_access_requests_decision_guard
BEFORE UPDATE OF status ON access_requests
FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION public.fermplot_guard_access_request_decision();
"""

_TRIGGERS = (
    (
        "trg_user_sessions_revocation_guard",
        "user_sessions",
        "fermplot_guard_user_session_revocation",
    ),
    (
        "trg_curation_actions_status_guard",
        "curation_actions",
        "fermplot_guard_curation_action_status",
    ),
    (
        "trg_access_requests_decision_guard",
        "access_requests",
        "fermplot_guard_access_request_decision",
    ),
)


def upgrade() -> None:
    """Install the three terminal-state guards."""
    op.execute(_GUARDS)


def downgrade() -> None:
    """Drop the guards; stored rows are untouched."""
    for trigger, table, function in _TRIGGERS:
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
        op.execute(f"DROP FUNCTION public.{function}()")
