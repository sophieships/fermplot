"""Drop unused run metrics and quarantined assignments and narrow study status.

Alpha needs a corpus reload through the slot rebuild. Downgrade restores the
previous schema with empty tables. Recovering dropped rows requires a backup.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "rebuild_deletions_20261208"
down_revision = "source_profile_scan_20261207"
branch_labels = None
depends_on = None

_STATES = ("planned", "active", "completed", "archived")
_MOVES = (
    ("planned", "active"),
    ("active", "completed"),
    ("completed", "active"),
    ("planned", "archived"),
    ("active", "archived"),
    ("completed", "archived"),
    ("archived", "planned"),
    ("archived", "active"),
    ("archived", "completed"),
)


def _replace_status_rules(states: tuple[str, ...], moves: tuple[tuple[str, str], ...]) -> None:
    vocabulary = ", ".join(f"'{state}'" for state in states)
    pairs = ",\n                ".join(f"('{source}', '{target}')" for source, target in moves)
    op.drop_constraint("chk_experiments_status", "experiments", type_="check")
    op.create_check_constraint("chk_experiments_status", "experiments", f"status IN ({vocabulary})")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.fermplot_guard_experiment_status() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF (OLD.status, NEW.status) NOT IN (
                {pairs}
            ) THEN
                RAISE EXCEPTION 'experiment % cannot move from % to %', OLD.id, OLD.status,
                    NEW.status USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$;
    """)


def upgrade() -> None:
    """Drop the retired tables and status."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table("run_metrics")
    op.drop_table("condition_assignments_quarantine")
    op.drop_constraint("chk_experiments_legacy_status", "experiments", type_="check")
    op.drop_column("experiments", "legacy_status")
    _replace_status_rules(_STATES, _MOVES)


def downgrade() -> None:
    """Restore the former status rules and recreate the dropped tables empty."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("experiments", sa.Column("legacy_status", sa.String(20), nullable=True))
    _replace_status_rules(
        (*_STATES, "legacy"), (*_MOVES, *(("legacy", state) for state in _STATES))
    )
    op.create_check_constraint(
        "chk_experiments_legacy_status",
        "experiments",
        "(status = 'legacy') = (legacy_status IS NOT NULL)",
    )
    op.create_table(
        "run_metrics",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "run_id", sa.Uuid(), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "measurement_type_id",
            sa.Uuid(),
            sa.ForeignKey("measurement_types.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("value_numeric", postgresql.DOUBLE_PRECISION()),
        sa.Column("value_text", sa.Text()),
        sa.Column("value_json", postgresql.JSONB()),
        sa.Column("metadata", postgresql.JSONB()),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index("idx_run_metrics_run", "run_metrics", ["run_id"])
    op.create_index("idx_run_metrics_type", "run_metrics", ["measurement_type_id"])
    op.create_table(
        "condition_assignments_quarantine",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("assignment", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="condition_quarantine_experiment_fkey",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "idx_condition_quarantine_experiment", "condition_assignments_quarantine", ["experiment_id"]
    )
    op.execute("""
        CREATE TRIGGER trg_run_metrics_immutable_lineage
        BEFORE UPDATE OF run_id ON run_metrics
        FOR EACH ROW EXECUTE FUNCTION fermplot_keep_lineage_identity('run_id');

        CREATE TRIGGER trg_condition_quarantine_immutable
        BEFORE UPDATE ON condition_assignments_quarantine
        FOR EACH ROW EXECUTE FUNCTION fermplot_refuse_update();

        CREATE TRIGGER trg_condition_quarantine_retained
        BEFORE DELETE ON condition_assignments_quarantine
        FOR EACH ROW EXECUTE FUNCTION fermplot_retain_experiment_history();
    """)
