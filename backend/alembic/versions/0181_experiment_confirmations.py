"""Keep a reviewed prediction with its planned validation unit.

Alpha does not need a corpus reload. Existing validation units have no commitment.

Revision ID: confirmations_20261221
Revises: effects_model_factors_20261218
"""

import sqlalchemy as sa
from alembic import op

revision = "confirmations_20261221"
down_revision = "effects_model_factors_20261218"
branch_labels = None
depends_on = None

_TABLE = "experiment_confirmations"
_SCOPE = ("experiment_id", "workspace_id")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        _TABLE,
        sa.Column("unit_id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("plan_revision_id", sa.Uuid(), nullable=False),
        sa.Column("change_id", sa.Uuid(), nullable=False),
        sa.Column("response_id", sa.Uuid(), nullable=False),
        sa.Column("spec_version_id", sa.Uuid(), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        *(
            sa.ForeignKeyConstraint(
                [column, *_SCOPE],
                [f"experiment_{table}.{key}" for key in ("id", *_SCOPE)],
                name=f"fk_confirmation_{name}",
                ondelete="CASCADE",
                deferrable=True if name == "change" else None,
                initially="DEFERRED" if name == "change" else None,
            )
            for name, column, table in (
                ("unit", "unit_id", "design_units"),
                ("plan", "plan_revision_id", "analysis_plan_revisions"),
                ("change", "change_id", "changes"),
            )
        ),
        sa.ForeignKeyConstraint(
            ["spec_version_id", "response_id", *_SCOPE],
            [f"experiment_response_spec_versions.{key}" for key in ("id", "response_id", *_SCOPE)],
            name="fk_confirmation_spec",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(*_SCOPE, "change_id", name="uq_confirmation_change"),
    )
    op.execute(f"""
        CREATE TRIGGER trg_confirmation_immutable BEFORE UPDATE ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_confirmation_retained BEFORE DELETE ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
    """)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT FROM {_TABLE})")):
        raise RuntimeError("Committed predictions cannot be represented by the previous schema.")
    op.drop_table(_TABLE)
