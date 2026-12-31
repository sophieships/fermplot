"""Add run and experiment discussions. Alpha needs no corpus reload.

Revision ID: notes_20261231
Revises: institutional_sign_in_20261231
"""

import sqlalchemy as sa

from alembic import op

revision = "notes_20261231"
down_revision = "institutional_sign_in_20261231"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "notes",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("workspace_id", sa.Uuid, nullable=False),
        sa.Column("run_id", sa.Uuid),
        sa.Column("experiment_id", sa.Uuid),
        sa.Column("parent_id", sa.Uuid),
        sa.Column("principal_id", sa.Uuid, nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True)),
        sa.Column("text", sa.String(4000)),
        sa.Column("time_hours", sa.Float),
        sa.Column("data_source_id", sa.Uuid),
        sa.Column("column_name", sa.String(255)),
        sa.Column("row_index", sa.Integer),
        sa.CheckConstraint(
            "run_id IS NOT NULL OR experiment_id IS NOT NULL", name="chk_notes_owner"
        ),
        sa.CheckConstraint("time_hours IS NULL OR run_id IS NOT NULL", name="chk_notes_time"),
        sa.CheckConstraint(
            "num_nonnulls(data_source_id, column_name, row_index) = 0 OR "
            "(num_nonnulls(column_name, row_index, run_id) = 3 AND time_hours IS NULL)",
            name="chk_notes_point",
        ),
        sa.ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="notes_source_fkey",
            ondelete="SET NULL (data_source_id)",
        ),
    )
    for owner in ("run", "experiment"):
        key = f"{owner}_id"
        op.create_index(f"ix_notes_{owner}", "notes", [key, "created_at"])
        op.create_foreign_key(
            f"notes_{owner}_fkey",
            "notes",
            f"{owner}s",
            [key, "workspace_id"],
            ["id", "workspace_id"],
            ondelete="CASCADE",
        )
        op.create_unique_constraint(f"uq_notes_{owner}", "notes", ["id", key])
        op.create_foreign_key(
            f"notes_parent_{owner}_fkey",
            "notes",
            "notes",
            ["parent_id", key],
            ["id", key],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM notes)")):
        raise RuntimeError("Export and remove notes before downgrading.")
    op.drop_table("notes")
