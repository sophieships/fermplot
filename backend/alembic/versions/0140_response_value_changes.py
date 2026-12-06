"""Record immutable changes to published response values.

Alpha needs no corpus reload. Downgrade refuses while value changes are recorded.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "response_values_20261206_01"
down_revision = "system_publication_20261206_01"
branch_labels = None
depends_on = None

TABLE = "experiment_response_value_changes"
JOB_KEY = ("id", "workspace_id", "experiment_id", "response_id", "run_id", "analysis_result_id")
CAUSES_CHECK = (
    "cardinality(causes) > 0 AND causes <@ ARRAY['release', 'catalogue', 'plan', 'data']::text[]"
)


def upgrade() -> None:
    """Create immutable storage for response value changes."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_unique_constraint("uq_response_jobs_cell_result", "response_jobs", JOB_KEY)
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        *(sa.Column(name, sa.Uuid(), nullable=False) for name in (
            "workspace_id", "experiment_id", "response_id", "run_id",
            "previous_job_id", "previous_result_id", "new_job_id", "new_result_id",
        )),
        *(column for side in ("previous", "new") for column in (
            sa.Column(f"{side}_outcome", sa.Text(), nullable=False),
            sa.Column(f"{side}_value", postgresql.DOUBLE_PRECISION()),
            sa.Column(f"{side}_reason", sa.Text()),
        )),
        sa.Column("causes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("release", sa.Text()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(
            ["experiment_id", "workspace_id"], ["experiments.id", "experiments.workspace_id"],
            name="response_value_changes_experiment_fkey", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"], ["runs.id", "runs.workspace_id"],
            name="response_value_changes_run_fkey",
        ),
        *(sa.ForeignKeyConstraint(
            [f"{side}_job_id", "workspace_id", "experiment_id", "response_id", "run_id",
             f"{side}_result_id"],
            [f"response_jobs.{column}" for column in JOB_KEY],
            name=f"response_value_changes_{side}_job_fkey", deferrable=True, initially="DEFERRED",
        ) for side in ("previous", "new")),
        sa.CheckConstraint(CAUSES_CHECK, name="chk_response_value_changes_causes"),
    )
    op.create_index("idx_response_value_changes_new_job", TABLE, ["new_job_id"], unique=True)
    op.create_index("idx_response_value_changes_cell", TABLE, [
        "workspace_id", "experiment_id", "response_id", "run_id", sa.text("id DESC"),
    ])
    op.execute(f"""
        CREATE FUNCTION public.fermplot_guard_response_value_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND NOT EXISTS (
                SELECT 1 FROM public.experiments
                WHERE id = OLD.experiment_id AND workspace_id = OLD.workspace_id
            ) THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'response value changes are immutable' USING ERRCODE = '23514';
        END $$;
        CREATE TRIGGER trg_response_value_changes_immutable BEFORE UPDATE OR DELETE
        ON public.{TABLE} FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_response_value_change();
        CREATE TRIGGER trg_response_value_changes_no_truncate BEFORE TRUNCATE
        ON public.{TABLE} FOR EACH STATEMENT EXECUTE FUNCTION public.fermplot_refuse_change();
    """)


def downgrade() -> None:
    """Remove response value change storage if it is empty."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE public.{TABLE} IN ACCESS EXCLUSIVE MODE")
    row_count = op.get_bind().execute(sa.text(f"SELECT count(*) FROM public.{TABLE}")).scalar_one()
    if row_count:
        raise RuntimeError(
            f"Cannot downgrade 0140 with rows in {TABLE} (row count {row_count}). "
            "Restore the backup taken before the upgrade with the matching released images."
        )
    op.drop_table(TABLE)
    op.execute("DROP FUNCTION public.fermplot_guard_response_value_change()")
    op.drop_constraint("uq_response_jobs_cell_result", "response_jobs", type_="unique")
