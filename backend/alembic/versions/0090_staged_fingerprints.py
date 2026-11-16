"""Store each staged file's layout fingerprint, so a batch lists files without reading them.

``staged_source_files.layout_fingerprint`` holds the fingerprint inspection reports for
the file when it is staged: that of the first reviewed layout reading it exactly, else
that of its drafted table, else nothing. A batch lists the staged files whose stored
fingerprint is an approved revision's without reading them again.

Staged files from before this revision carry no fingerprint and are listed in no batch
until staged again. No other row is written or rewritten, so alpha needs no corpus
reload.

Revision ID: staged_fingerprints_20261116_01
Revises: point_overrides_20261116_01
Create Date: 2026-11-16
"""

import sqlalchemy as sa
from alembic import op

revision = "staged_fingerprints_20261116_01"
down_revision = "point_overrides_20261116_01"
branch_labels = None
depends_on = None

_FINGERPRINT = "layout_fingerprint IS NULL OR layout_fingerprint ~ '^layout-v[0-9]+:[0-9a-f]{64}$'"


def upgrade() -> None:
    """Add the staged file fingerprint and the index a batch listing reads."""
    op.add_column("staged_source_files", sa.Column("layout_fingerprint", sa.Text()))
    op.create_check_constraint(
        "chk_staged_source_files_layout_fingerprint", "staged_source_files", _FINGERPRINT
    )
    op.create_index(
        "idx_staged_source_files_workspace_fingerprint",
        "staged_source_files",
        ["workspace_id", "layout_fingerprint"],
    )


def downgrade() -> None:
    """Drop the staged file fingerprint."""
    op.drop_index("idx_staged_source_files_workspace_fingerprint", "staged_source_files")
    op.drop_constraint(
        "chk_staged_source_files_layout_fingerprint", "staged_source_files", type_="check"
    )
    op.drop_column("staged_source_files", "layout_fingerprint")
