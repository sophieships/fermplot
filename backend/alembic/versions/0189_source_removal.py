"""Keep removed source rows available for restoration. Alpha needs no corpus reload."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "source_removal_20261231"
down_revision = "treatment_comparison_20261230"
branch_labels = None
depends_on = None

_INDEX = "ix_data_sources_run_checksum_interpretation"


def _replace_index(predicate: str) -> None:
    op.drop_index(_INDEX, table_name="data_sources")
    op.create_index(
        _INDEX,
        "data_sources",
        ["run_id", "checksum", "interpretation_fingerprint"],
        unique=True,
        postgresql_where=sa.text(predicate),
    )


def upgrade() -> None:
    op.add_column("sample_imports", sa.Column("reported", JSONB))
    op.add_column("data_sources", sa.Column("replaced_by_id", sa.UUID))
    op.add_column("data_sources", sa.Column("replacement_group", sa.UUID))
    op.create_foreign_key(
        "fk_replacement_owner",
        "data_sources",
        "data_sources",
        ["replaced_by_id", "workspace_id"],
        ["id", "workspace_id"],
    )
    op.add_column("data_sources", sa.Column("removed_at", sa.DateTime(timezone=True)))
    _replace_index("checksum IS NOT NULL AND removed_at IS NULL")
    op.create_table(
        "removed_source_rows",
        sa.Column("data_source_id", sa.UUID, primary_key=True),
        sa.Column("kind", sa.Text, primary_key=True),
        sa.Column("row_id", sa.UUID, primary_key=True),
        sa.Column("workspace_id", sa.UUID, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="fk_removed_source_owner",
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM data_sources WHERE removed_at IS NOT NULL)")
    ):
        raise RuntimeError("Restore removed files before downgrading")
    op.drop_table("removed_source_rows")
    op.drop_constraint("fk_replacement_owner", "data_sources", type_="foreignkey")
    op.drop_column("data_sources", "replacement_group")
    op.drop_column("data_sources", "replaced_by_id")
    op.drop_column("sample_imports", "reported")
    _replace_index("checksum IS NOT NULL")
    op.drop_column("data_sources", "removed_at")
