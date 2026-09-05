"""Fence scientific publication against concurrent catalogue edits.

Revision ID: scientific_catalog_20260905_01
Revises: experiment_binding_20260905_01
Create Date: 2026-09-05
"""

from alembic import op

revision = "scientific_catalog_20260905_01"
down_revision = "experiment_binding_20260905_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Install a transactional singleton advanced by every catalogue write."""
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        LOCK TABLE public.measurement_types, public.units, public.unit_aliases
            IN SHARE ROW EXCLUSIVE MODE;

        CREATE TABLE public.scientific_catalog_epoch (
            id SMALLINT PRIMARY KEY,
            revision BIGINT NOT NULL,
            CONSTRAINT chk_scientific_catalog_epoch_singleton CHECK (id = 1),
            CONSTRAINT chk_scientific_catalog_epoch_revision CHECK (revision >= 0)
        );
        INSERT INTO public.scientific_catalog_epoch (id, revision) VALUES (1, 0);

        CREATE FUNCTION public.fermplot_guard_scientific_catalog_epoch()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF NEW.id = OLD.id AND NEW.revision = OLD.revision + 1 THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'scientific catalogue epoch identity is retained and advances by one'
                USING ERRCODE = '23514';
        END $$;

        CREATE TRIGGER trg_scientific_catalog_epoch_retained
        BEFORE INSERT OR UPDATE OR DELETE ON public.scientific_catalog_epoch
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_scientific_catalog_epoch();
        CREATE TRIGGER trg_scientific_catalog_epoch_no_truncate
        BEFORE TRUNCATE ON public.scientific_catalog_epoch
        FOR EACH STATEMENT EXECUTE FUNCTION public.fermplot_guard_scientific_catalog_epoch();

        CREATE FUNCTION public.fermplot_advance_scientific_catalog_epoch()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE public.scientific_catalog_epoch SET revision = revision + 1 WHERE id = 1;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'scientific catalogue epoch is missing' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;
    """)
    for table in ("measurement_types", "units", "unit_aliases"):
        op.execute(f"""
            CREATE TRIGGER trg_{table}_catalog_epoch
            AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.{table}
            FOR EACH STATEMENT EXECUTE FUNCTION public.fermplot_advance_scientific_catalog_epoch();
        """)


def downgrade() -> None:
    """Remove the fence without changing catalogue contents."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in ("measurement_types", "units", "unit_aliases"):
        op.execute(f"DROP TRIGGER trg_{table}_catalog_epoch ON public.{table}")
    op.execute("""
        DROP FUNCTION public.fermplot_advance_scientific_catalog_epoch();
        DROP TABLE public.scientific_catalog_epoch;
        DROP FUNCTION public.fermplot_guard_scientific_catalog_epoch();
    """)
