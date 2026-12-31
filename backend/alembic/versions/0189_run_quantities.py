"""Keep one run quantity declaration per retained computation request.

Alpha needs no corpus reload. Downgrade refuses while declarations exist.
"""

import sqlalchemy as sa

from alembic import op

revision = "run_quantities_20261231"
down_revision = "treatment_comparison_20261230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE run_quantities (
        id uuid PRIMARY KEY,
        workspace_id uuid NOT NULL,
        run_id uuid NOT NULL,
        quantity_id uuid NOT NULL,
        spec_version_id uuid NOT NULL,
        name varchar(100) NOT NULL,
        spec jsonb NOT NULL,
        method varchar(64) NOT NULL,
        run_data_revision bigint NOT NULL,
        catalogue_epoch bigint NOT NULL,
        plan_registration_id uuid NOT NULL REFERENCES pilot_catalogue_registrations(id),
        implementation_digest varchar(64) NOT NULL,
        resolver_implementation_digest varchar(64) NOT NULL,
        analysis_run_id uuid,
        analysis_result_id uuid,
        closed_at timestamptz,
        CONSTRAINT uq_quantity_job_run UNIQUE (id, run_id, workspace_id),
        FOREIGN KEY (run_id, workspace_id) REFERENCES runs(id, workspace_id) ON DELETE CASCADE,
        FOREIGN KEY (id, workspace_id) REFERENCES jobs(id, workspace_id) ON DELETE CASCADE,
        FOREIGN KEY (quantity_id, run_id, workspace_id)
            REFERENCES run_quantities(id, run_id, workspace_id),
        FOREIGN KEY (spec_version_id, run_id, workspace_id)
            REFERENCES run_quantities(id, run_id, workspace_id),
        FOREIGN KEY (analysis_run_id, run_id, workspace_id)
            REFERENCES analysis_runs(id, run_id, workspace_id),
        FOREIGN KEY (analysis_result_id, analysis_run_id)
            REFERENCES analysis_results(id, analysis_run_id),
        CONSTRAINT chk_quantity_publication CHECK (
            (analysis_run_id IS NULL) = (analysis_result_id IS NULL)
        )
    );
    CREATE UNIQUE INDEX uq_quantity_active ON run_quantities(quantity_id) WHERE closed_at IS NULL;
    CREATE UNIQUE INDEX uq_quantity_name ON run_quantities(run_id, lower(name)) WHERE closed_at IS NULL;
    CREATE INDEX idx_quantity_history ON run_quantities(run_id, quantity_id);
    CREATE FUNCTION fermplot_guard_quantity() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF OLD.closed_at IS NOT NULL OR
           (to_jsonb(OLD) - ARRAY['closed_at','analysis_run_id','analysis_result_id'])
            <> (to_jsonb(NEW) - ARRAY['closed_at','analysis_run_id','analysis_result_id'])
           OR ((OLD.analysis_run_id IS NOT NULL OR NEW.closed_at IS NOT NULL)
               AND (OLD.analysis_run_id, OLD.analysis_result_id)
                  IS DISTINCT FROM (NEW.analysis_run_id, NEW.analysis_result_id)) THEN
            RAISE EXCEPTION 'Quantity declarations are immutable' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER trg_quantity_guard BEFORE UPDATE ON run_quantities
        FOR EACH ROW EXECUTE FUNCTION fermplot_guard_quantity();
    """)


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM run_quantities)")):
        raise RuntimeError("Run quantities exist")
    op.drop_table("run_quantities")
    op.execute("DROP FUNCTION fermplot_guard_quantity()")
