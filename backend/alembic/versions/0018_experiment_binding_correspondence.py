"""Require current execution pointers and open binding intervals to agree.

Revision ID: experiment_binding_20260905_01
Revises: acquisition_identity_20260905_01
Create Date: 2026-09-05
"""

from alembic import op

revision = "experiment_binding_20260905_01"
down_revision = "acquisition_identity_20260905_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Validate retained bindings and enforce correspondence at transaction commit."""
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        LOCK TABLE public.runs, public.experiment_design_units,
            public.experiment_unit_bindings IN SHARE ROW EXCLUSIVE MODE;

        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM public.experiment_design_units AS unit
                LEFT JOIN public.experiment_unit_bindings AS binding
                    ON binding.unit_id = unit.id AND binding.unbound_at IS NULL
                LEFT JOIN public.runs AS run ON run.id = unit.current_run_id
                WHERE (unit.current_run_id IS NULL AND binding.id IS NOT NULL)
                   OR (unit.current_run_id IS NOT NULL AND (
                       binding.id IS NULL
                       OR binding.run_id IS DISTINCT FROM unit.current_run_id
                       OR binding.experiment_id IS DISTINCT FROM unit.experiment_id
                       OR binding.workspace_id IS DISTINCT FROM unit.workspace_id
                       OR run.experiment_id IS DISTINCT FROM unit.experiment_id
                       OR run.workspace_id IS DISTINCT FROM unit.workspace_id
                   ))
            ) OR EXISTS (
                SELECT 1 FROM public.experiment_unit_bindings AS binding
                LEFT JOIN public.experiment_design_units AS unit ON unit.id = binding.unit_id
                WHERE binding.unbound_at IS NULL AND unit.id IS NULL
            ) THEN
                RAISE EXCEPTION 'existing execution binding correspondence is inconsistent'
                    USING ERRCODE = '23514';
            END IF;
        END $$;

        CREATE FUNCTION public.fermplot_assert_unit_binding_correspondence(unit_uuid uuid)
        RETURNS void LANGUAGE plpgsql AS $$
        DECLARE
            unit_row record;
            binding_row record;
            run_row record;
        BEGIN
            SELECT id, current_run_id, experiment_id, workspace_id INTO unit_row
                FROM public.experiment_design_units WHERE id = unit_uuid FOR SHARE;
            IF NOT FOUND THEN
                IF EXISTS (SELECT 1 FROM public.experiment_unit_bindings
                    WHERE unit_id = unit_uuid AND unbound_at IS NULL) THEN
                    RAISE EXCEPTION 'open execution binding has no planned unit'
                        USING ERRCODE = '23514';
                END IF;
                RETURN;
            END IF;

            SELECT id, run_id, experiment_id, workspace_id INTO binding_row
                FROM public.experiment_unit_bindings
                WHERE unit_id = unit_uuid AND unbound_at IS NULL FOR SHARE;
            IF unit_row.current_run_id IS NULL THEN
                IF FOUND THEN
                    RAISE EXCEPTION 'open execution binding has no current pointer'
                        USING ERRCODE = '23514';
                END IF;
                RETURN;
            END IF;
            IF NOT FOUND
               OR binding_row.run_id IS DISTINCT FROM unit_row.current_run_id
               OR binding_row.experiment_id IS DISTINCT FROM unit_row.experiment_id
               OR binding_row.workspace_id IS DISTINCT FROM unit_row.workspace_id THEN
                RAISE EXCEPTION 'current execution pointer has no matching open binding'
                    USING ERRCODE = '23514';
            END IF;

            SELECT experiment_id, workspace_id INTO run_row FROM public.runs
                WHERE id = unit_row.current_run_id FOR SHARE;
            IF NOT FOUND OR run_row.experiment_id IS DISTINCT FROM unit_row.experiment_id
               OR run_row.workspace_id IS DISTINCT FROM unit_row.workspace_id THEN
                RAISE EXCEPTION 'current execution home differs from its planned unit'
                    USING ERRCODE = '23514';
            END IF;
        END $$;

        CREATE FUNCTION public.fermplot_check_unit_binding_correspondence()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM public.fermplot_assert_unit_binding_correspondence(NEW.id);
            RETURN NULL;
        END $$;

        CREATE FUNCTION public.fermplot_check_interval_binding_correspondence()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM public.fermplot_assert_unit_binding_correspondence(NEW.unit_id);
            RETURN NULL;
        END $$;

        CREATE CONSTRAINT TRIGGER trg_design_units_binding_correspondence
        AFTER INSERT OR UPDATE OF current_run_id ON public.experiment_design_units
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_unit_binding_correspondence();

        CREATE CONSTRAINT TRIGGER trg_binding_intervals_correspondence
        AFTER INSERT OR UPDATE ON public.experiment_unit_bindings
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_interval_binding_correspondence();
    """)


def downgrade() -> None:
    """Remove only the new correspondence checks, retaining all binding evidence."""
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        DROP TRIGGER trg_binding_intervals_correspondence ON public.experiment_unit_bindings;
        DROP TRIGGER trg_design_units_binding_correspondence ON public.experiment_design_units;
        DROP FUNCTION public.fermplot_check_interval_binding_correspondence();
        DROP FUNCTION public.fermplot_check_unit_binding_correspondence();
        DROP FUNCTION public.fermplot_assert_unit_binding_correspondence(uuid);
    """)
