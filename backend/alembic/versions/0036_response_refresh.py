"""Pin response dependencies and order admissions without rewriting retained evidence.

Revision ID: response_refresh_20260912_01
Revises: report_publication_20260906_01
Create Date: 2026-09-12
"""

import sqlalchemy as sa
from alembic import op

revision = "response_refresh_20260912_01"
down_revision = "report_publication_20260906_01"
branch_labels = None
depends_on = None

_SELECTION = (
    "cardinality(run_ids) BETWEEN 1 AND 512 "
    "AND cardinality(spec_version_ids) BETWEEN 1 AND 12 "
    "AND admission_kind IN ('recompute', 'refresh') "
    "AND job_count BETWEEN 0 AND 6144 "
    "AND job_count <= cardinality(run_ids) * cardinality(spec_version_ids) "
    "AND (admission_kind = 'refresh' OR "
    "job_count = cardinality(run_ids) * cardinality(spec_version_ids))"
)
_DEPENDENCIES = (
    "admission_order > 0 AND ((dependency_digest IS NULL "
    "AND resolver_implementation_digest IS NULL AND run_data_revision IS NULL "
    "AND catalogue_epoch IS NULL) OR (dependency_digest IS NOT NULL "
    "AND dependency_digest ~ '^[0-9a-f]{64}$' "
    "AND resolver_implementation_digest IS NOT NULL "
    "AND resolver_implementation_digest ~ '^[0-9a-f]{64}$' "
    "AND run_data_revision IS NOT NULL AND run_data_revision >= 0 "
    "AND catalogue_epoch IS NOT NULL AND catalogue_epoch >= 0))"
)


def upgrade() -> None:
    """Preserve legacy jobs, manifests and pointers while pinning new admissions."""
    op.add_column("response_job_batches", sa.Column(
        "admission_kind", sa.String(12), nullable=False, server_default=sa.text("'recompute'")
    ))
    op.drop_constraint("chk_response_job_batches_selection", "response_job_batches")
    op.create_check_constraint("chk_response_job_batches_selection", "response_job_batches", _SELECTION)
    for name in ("resolver_implementation_digest", "dependency_digest"):
        op.add_column("response_jobs", sa.Column(name, sa.String(64), nullable=True))
    for name in ("run_data_revision", "catalogue_epoch", "admission_order"):
        op.add_column("response_jobs", sa.Column(name, sa.BigInteger, nullable=True))
    op.execute("CREATE SEQUENCE public.response_job_admission_order_seq AS bigint")
    op.execute("ALTER SEQUENCE public.response_job_admission_order_seq OWNED BY response_jobs.admission_order")
    # Legacy rows have no admission pins. Only their stable history order is backfilled.
    op.execute("ALTER TABLE response_jobs DISABLE TRIGGER trg_response_jobs_guard")
    op.execute("""
        WITH ordered AS (
            SELECT id, row_number() OVER (ORDER BY created_at, id) AS ordinal FROM response_jobs
        ) UPDATE response_jobs AS job SET admission_order = ordered.ordinal
          FROM ordered WHERE ordered.id = job.id
    """)
    op.execute("ALTER TABLE response_jobs ENABLE TRIGGER trg_response_jobs_guard")
    op.execute("""
        SELECT setval('public.response_job_admission_order_seq',
                      COALESCE((SELECT max(admission_order) FROM response_jobs), 0) + 1, false)
    """)
    op.alter_column("response_jobs", "admission_order", nullable=False,
                    server_default=sa.text("nextval('response_job_admission_order_seq'::regclass)"))
    op.create_check_constraint("chk_response_jobs_dependencies", "response_jobs", _DEPENDENCIES)
    op.create_index("idx_response_jobs_dependency", "response_jobs", [
        "workspace_id", "experiment_id", "dependency_digest", "admission_order"
    ])
    op.execute("""
        CREATE FUNCTION public.fermplot_guard_response_dependencies() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' AND NEW.dependency_digest IS NULL THEN
                RAISE EXCEPTION 'new response jobs require dependency pins' USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'UPDATE' AND
                ROW(NEW.resolver_implementation_digest, NEW.dependency_digest,
                    NEW.run_data_revision, NEW.catalogue_epoch, NEW.admission_order)
                IS DISTINCT FROM
                ROW(OLD.resolver_implementation_digest, OLD.dependency_digest,
                    OLD.run_data_revision, OLD.catalogue_epoch, OLD.admission_order) THEN
                RAISE EXCEPTION 'response job dependency identity is immutable' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_response_jobs_dependencies BEFORE INSERT OR UPDATE ON response_jobs
        FOR EACH ROW EXECUTE FUNCTION fermplot_guard_response_dependencies();

        CREATE FUNCTION public.fermplot_order_response_results() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE previous_job record; next_job record;
        BEGIN
            SELECT admission_order, dependency_digest INTO previous_job
              FROM public.response_jobs WHERE id = OLD.job_id;
            SELECT admission_order, dependency_digest INTO next_job
              FROM public.response_jobs WHERE id = NEW.job_id;
            IF next_job.admission_order < previous_job.admission_order THEN
                RAISE EXCEPTION 'response result pointer cannot move to an older admission'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_response_results_admission BEFORE UPDATE ON experiment_response_results
        FOR EACH ROW EXECUTE FUNCTION fermplot_order_response_results();
    """)


def downgrade() -> None:
    """Remove unused refresh machinery without discarding pinned admissions or legacy evidence."""
    op.execute("LOCK TABLE public.response_job_batches, public.response_jobs IN ACCESS EXCLUSIVE MODE")
    retained = op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM public.response_job_batches WHERE admission_kind = 'refresh') "
        "OR EXISTS (SELECT 1 FROM public.response_jobs WHERE dependency_digest IS NOT NULL)"
    )).scalar_one()
    if retained:
        raise RuntimeError("Cannot downgrade retained response refresh admissions")
    op.execute("DROP TRIGGER trg_response_results_admission ON public.experiment_response_results")
    op.execute("DROP FUNCTION public.fermplot_order_response_results()")
    op.execute("DROP TRIGGER trg_response_jobs_dependencies ON public.response_jobs")
    op.execute("DROP FUNCTION public.fermplot_guard_response_dependencies()")
    op.drop_index("idx_response_jobs_dependency", table_name="response_jobs")
    op.drop_constraint("chk_response_jobs_dependencies", "response_jobs", type_="check")
    for name in (
        "dependency_digest", "resolver_implementation_digest", "run_data_revision",
        "catalogue_epoch", "admission_order",
    ):
        op.drop_column("response_jobs", name)
    op.drop_constraint("chk_response_job_batches_selection", "response_job_batches", type_="check")
    op.drop_column("response_job_batches", "admission_kind")
    op.create_check_constraint("chk_response_job_batches_selection", "response_job_batches",
        "cardinality(run_ids) BETWEEN 1 AND 512 "
        "AND cardinality(spec_version_ids) BETWEEN 1 AND 12 "
        "AND job_count = cardinality(run_ids) * cardinality(spec_version_ids) "
        "AND job_count <= 6144",
    )
