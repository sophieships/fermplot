"""Give reset links their own generation and let both link generations only move forward.

Each account's reset generation starts at its link generation, so every reset link that
was live before this revision stays live.

Revision ID: link_forward_20261107_01
Revises: response_failure_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "link_forward_20261107_01"
down_revision = "response_failure_20261107_01"
branch_labels = None
depends_on = None

_CHECK = "chk_users_link_generations_nonnegative"
_FUNCTION = "fermplot_guard_user_link_generations"


def upgrade() -> None:
    """Add the reset generation, its CHECK and the guard that refuses a lower generation."""
    op.execute("ALTER TABLE users ADD COLUMN reset_generation INTEGER NOT NULL DEFAULT 0")
    op.execute("UPDATE users SET reset_generation = link_generation")
    op.create_check_constraint(
        _CHECK, "users", "link_generation >= 0 AND reset_generation >= 0"
    )
    op.execute(
        f"""
        CREATE FUNCTION public.{_FUNCTION}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.link_generation < OLD.link_generation
                OR NEW.reset_generation < OLD.reset_generation THEN
                RAISE EXCEPTION 'user % link generations cannot move back', OLD.id
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$;

        CREATE TRIGGER users_guard_link_generations
        BEFORE UPDATE OF link_generation, reset_generation ON users
        FOR EACH ROW
        EXECUTE FUNCTION {_FUNCTION}();
        """
    )


def downgrade() -> None:
    """Drop the guard, the CHECK and the reset generation."""
    op.execute("DROP TRIGGER users_guard_link_generations ON users")
    op.execute(f"DROP FUNCTION public.{_FUNCTION}()")
    op.drop_constraint(_CHECK, "users", type_="check")
    op.execute("ALTER TABLE users DROP COLUMN reset_generation")
