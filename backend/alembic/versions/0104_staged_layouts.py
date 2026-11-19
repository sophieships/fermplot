"""Record each table a staged file holds, so a revision takes a file by the table it reads.

One new table, ``staged_source_file_layouts``: per staged file, the sheet a table stands on
(none for a delimited file) and its layout fingerprint, for the table each reviewed layout
read exactly when the file was staged, each table a workbook's sheets were surveyed to
hold, and a delimited file's drafted table. A batch, a split and the listing of a
revision's files take a file only when it holds a table on the revision's sheet with the
revision's fingerprint. A row belongs to its staged file's workspace through a composite
key and is deleted with the file. Nothing lists by ``staged_source_files.layout_fingerprint``
any more, so its index is dropped.

Staged files from before this revision hold no table: no batch lists or accepts them and
no split takes them under a revision until they are staged again. No other row is written
or rewritten, so alpha needs no corpus reload. Downgrade drops the recorded tables and
restores the index.

Revision ID: staged_layouts_20261119_01
Revises: replay_outcomes_20261119_01
Create Date: 2026-11-19
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "staged_layouts_20261119_01"
down_revision = "replay_outcomes_20261119_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TABLE = "staged_source_file_layouts"
_FINGERPRINT = "layout_fingerprint ~ '^layout-v[0-9]+:[0-9a-f]{64}$'"


def upgrade() -> None:
    """Add the staged file tables and drop the index of the single stored fingerprint."""
    op.create_unique_constraint(
        "uq_staged_source_files_id_workspace", "staged_source_files", ["id", "workspace_id"]
    )
    op.create_table(
        _TABLE,
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("staged_source_file_id", _UUID, nullable=False),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("sheet", sa.Text()),
        sa.Column("layout_fingerprint", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["staged_source_file_id", "workspace_id"],
            ["staged_source_files.id", "staged_source_files.workspace_id"],
            name="fk_staged_source_file_layouts_file_owner",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_FINGERPRINT, name="chk_staged_source_file_layouts_fingerprint"),
    )
    op.create_index(
        "uq_staged_source_file_layouts_table",
        _TABLE,
        ["staged_source_file_id", "sheet", "layout_fingerprint"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "idx_staged_source_file_layouts_workspace_fingerprint",
        _TABLE,
        ["workspace_id", "layout_fingerprint"],
    )
    op.drop_index("idx_staged_source_files_workspace_fingerprint", "staged_source_files")


def downgrade() -> None:
    """Drop the staged file tables and restore the index of the single stored fingerprint."""
    op.create_index(
        "idx_staged_source_files_workspace_fingerprint",
        "staged_source_files",
        ["workspace_id", "layout_fingerprint"],
    )
    op.drop_table(_TABLE)
    op.drop_constraint("uq_staged_source_files_id_workspace", "staged_source_files", type_="unique")
