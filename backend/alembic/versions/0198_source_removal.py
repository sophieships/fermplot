"""Keep removed source rows available for restoration. Alpha needs no corpus reload."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "source_removal_20261231"
down_revision = "source_preview_jobs_20261231"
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


def _source_kinds(kinds: str) -> None:
    name = "chk_data_sources_source_kind"
    op.drop_constraint(name, "data_sources", type_="check")
    op.create_check_constraint(name, "data_sources", f"source_kind IN ({kinds})")


def upgrade() -> None:
    _source_kinds("'timeseries','assay','events'")
    op.execute("""
        INSERT INTO data_sources (workspace_id,run_id,source_type,source_kind,source_name)
        SELECT DISTINCT r.workspace_id,r.id,'event_import','events',e.import_source->>'filename'
        FROM run_events e JOIN runs r ON e.run_id=r.id WHERE e.import_source IS NOT NULL
    """)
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
    op.execute("DELETE FROM data_sources WHERE source_kind='events'")
    _source_kinds("'timeseries','assay'")
    op.drop_table("removed_source_rows")
    op.drop_constraint("fk_replacement_owner", "data_sources", type_="foreignkey")
    op.drop_column("data_sources", "replacement_group")
    op.drop_column("data_sources", "replaced_by_id")
    op.drop_column("sample_imports", "reported")
    _replace_index("checksum IS NOT NULL")
    op.drop_column("data_sources", "removed_at")
