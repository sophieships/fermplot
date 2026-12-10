"""Index ingestion filename searches.

This revision changes no stored data. Alpha does not need a corpus reload.

Revision ID: ingestion_filename_20261210
Revises: workspace_citation_20261209
"""

from alembic import op

revision = "ingestion_filename_20261210"
down_revision = "workspace_citation_20261209"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.create_index(
        "idx_uploaded_files_filename_trgm",
        "uploaded_files",
        ["filename"],
        postgresql_using="gin",
        postgresql_ops={"filename": "gin_trgm_ops"},
    )
    op.create_index(
        "idx_data_sources_uploaded_file_workspace",
        "data_sources",
        ["uploaded_file_id", "workspace_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_data_sources_uploaded_file_workspace", table_name="data_sources")
    op.drop_index("idx_uploaded_files_filename_trgm", table_name="uploaded_files")
