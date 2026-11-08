"""List the moves the curation action and access request guards allow.

Revision 0070 refused listed moves, so a status added to either vocabulary later would
pass its guard. A curation action now changes status only from ``applied`` to
``reversed``, and an access request only from ``pending`` to ``approved`` or
``declined``. The revision only replaces the two trigger functions, so every stored row
stays valid.

Revision ID: guard_allowlists_20261108_01
Revises: queued_cancel_20261108_01
Create Date: 2026-11-08
"""

from alembic import op

revision = "guard_allowlists_20261108_01"
down_revision = "queued_cancel_20261108_01"
branch_labels = None
depends_on = None

_REVERSER = """
    IF OLD.reversed_by_action_id IS NOT NULL
       AND NEW.reversed_by_action_id IS DISTINCT FROM OLD.reversed_by_action_id THEN
        RAISE EXCEPTION 'curation action % keeps its reverser', OLD.id USING ERRCODE = '23514';
    END IF;
"""

_ALLOWED = f"""
CREATE OR REPLACE FUNCTION public.fermplot_guard_curation_action_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status
       AND (OLD.status::text, NEW.status::text) NOT IN (('applied', 'reversed')) THEN
        RAISE EXCEPTION 'curation action % cannot move from % to %', OLD.id, OLD.status,
            NEW.status USING ERRCODE = '23514';
    END IF;{_REVERSER}    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.fermplot_guard_access_request_decision() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (OLD.status::text, NEW.status::text) NOT IN (
        ('pending', 'approved'),
        ('pending', 'declined')
    ) THEN
        RAISE EXCEPTION 'access request % cannot move from % to %', OLD.id, OLD.status,
            NEW.status USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""

_REFUSED = f"""
CREATE OR REPLACE FUNCTION public.fermplot_guard_curation_action_status() RETURNS trigger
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
    END IF;{_REVERSER}    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.fermplot_guard_access_request_decision() RETURNS trigger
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
"""


def upgrade() -> None:
    """Replace both guard functions with allow-lists."""
    op.execute(_ALLOWED)


def downgrade() -> None:
    """Restore revision 0070's guard functions."""
    op.execute(_REFUSED)
