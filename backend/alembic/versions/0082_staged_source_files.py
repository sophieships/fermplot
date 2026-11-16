"""Hold a lab file on the retained volume, unparsed, until an upload reads it.

One additive table, ``staged_source_files``. A row names the workspace that owns the
staged bytes, their root-relative path, size, SHA-256 and detected media type, who staged
them, when, and when they expire. The upload reservation that charges the bytes belongs
to the same workspace through a composite foreign key onto
``scientific_storage_reservations (id, workspace_id)``, and one reservation charges at
most one staged file. Every reference is ``ON DELETE RESTRICT``.

Nothing existing is altered and no row is written, so alpha needs no corpus reload.
Downgrade drops the table; a staged file still on disk is then left to the upload
reservation reconciler, which removes a row-less writer's files and releases its charge.

Revision ID: staged_sources_20261115_01
Revises: clock_alignment_20261115_01
Create Date: 2026-11-15
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "staged_sources_20261115_01"
down_revision = "clock_alignment_20261115_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)


def upgrade() -> None:
    """Create the staged source file table, its owner keys and its listing indexes."""
    op.create_table(
        "staged_source_files",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("reservation_id", _UUID, nullable=True),
        sa.Column("original_name", sa.String(255), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("media_type", sa.String(255), nullable=False),
        sa.Column("staged_by", sa.String(255), nullable=False),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("expires_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["reservation_id", "workspace_id"],
            [
                "scientific_storage_reservations.id",
                "scientific_storage_reservations.workspace_id",
            ],
            name="fk_staged_source_files_reservation_owner",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("reservation_id", name="uq_staged_source_files_reservation"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="chk_staged_source_files_sha256"),
        sa.CheckConstraint("size_bytes > 0", name="chk_staged_source_files_size"),
        sa.CheckConstraint("expires_at > created_at", name="chk_staged_source_files_expiry"),
    )
    op.create_index(
        "idx_staged_source_files_workspace_created",
        "staged_source_files",
        ["workspace_id", "created_at", "id"],
    )
    op.create_index("idx_staged_source_files_expires", "staged_source_files", ["expires_at"])


def downgrade() -> None:
    """Drop the staged source file table."""
    op.drop_table("staged_source_files")
