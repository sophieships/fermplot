"""Let a retained scientific chunk be stored zlib-compressed, as format version 2.

``chk_scientific_blob_size`` on ``scientific_blobs`` now allows ``format_version`` 1 or 2.
A version 2 file holds the chunk's canonical records compressed with zlib, and the row's
``sha256`` and ``byte_length`` cover the compressed file. Version 1 rows and their files
stay as they are and remain readable, so nothing is rewritten, no retained result goes
stale and alpha needs no corpus reload.

The downgrade restores the version 1 check. It fails while a version 2 row exists: an
older reader cannot decode that file.

Revision ID: compressed_chunks_20261119_01
Revises: assay_censoring_20261118_01
Create Date: 2026-11-19
"""

from alembic import op

revision = "compressed_chunks_20261119_01"
down_revision = "assay_censoring_20261118_01"
branch_labels = None
depends_on = None

_TABLE = "scientific_blobs"
_CHECK = "chk_scientific_blob_size"
_SIZE = "byte_length > 0 AND byte_length <= 4194304"


def upgrade() -> None:
    """Allow format versions 1 and 2."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, f"{_SIZE} AND format_version IN (1, 2)")


def downgrade() -> None:
    """Allow format version 1 only."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, f"{_SIZE} AND format_version = 1")
