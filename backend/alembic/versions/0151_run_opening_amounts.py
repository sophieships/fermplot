"""Store declared zero opening amounts. Alpha needs no corpus reload."""

import sqlalchemy as sa

from alembic import op

revision = "opening_amounts_20261206"
down_revision = "equivalence_targets_20261206"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add zero declarations with run ownership and species integrity."""
    op.create_table(
        "run_opening_amounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("species", sa.String(50), sa.ForeignKey("species.code"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("principal_id", sa.Uuid(), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("declared_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "species", name="uq_run_opening_amounts_run_species"),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            ondelete="CASCADE",
            name="run_opening_amounts_run_id_fkey",
        ),
        sa.CheckConstraint(
            "length(reason) <= 500 AND reason ~ '[^[:space:]]'",
            name="chk_run_opening_amounts_reason",
        ),
    )


def downgrade() -> None:
    """Drop the declarations while preserving run audit history."""
    op.drop_table("run_opening_amounts")
