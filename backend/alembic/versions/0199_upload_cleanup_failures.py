"""Record the paths an upload writer failed to unlink on the reservation that charged them.

One additive table, ``upload_cleanup_failures``: one row per reservation and
storage-root-relative path. A composite foreign key onto
``scientific_storage_reservations (id, workspace_id)`` keeps a row in its reservation's
workspace, and every reference is ``ON DELETE RESTRICT``. The upload reservation
reconciler reads these rows in place of the ``cleanup_failed`` upload audit rows.

The upgrade copies the path of every existing ``cleanup_failed`` audit row onto the upload
reservation of the same workspace and request, so the reconciler sees the same failures
before and after it. Nothing existing is altered, so alpha needs no corpus reload. The
downgrade drops the table; the audit rows still name every failure.

Revision ID: cleanup_failures_20261119_01
Revises: assay_censoring_20261118_01
Create Date: 2026-11-19
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "cleanup_failures_20261119_01"
down_revision = "assay_censoring_20261118_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)


def upgrade() -> None:
    """Create the cleanup failure table and copy the failures the audit rows name."""
    op.create_table(
        "upload_cleanup_failures",
        sa.Column("reservation_id", _UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("path", sa.Text(), primary_key=True),
        sa.ForeignKeyConstraint(
            ["reservation_id", "workspace_id"],
            [
                "scientific_storage_reservations.id",
                "scientific_storage_reservations.workspace_id",
            ],
            name="fk_upload_cleanup_failures_reservation_owner",
            ondelete="RESTRICT",
        ),
    )
    op.execute(
        """
        INSERT INTO upload_cleanup_failures (reservation_id, workspace_id, path)
        SELECT DISTINCT reservation.id, reservation.workspace_id, audit.after_json->>'path'
        FROM audit_logs AS audit
        JOIN scientific_storage_reservations AS reservation
          ON reservation.workspace_id = audit.workspace_id
         AND reservation.request_id::text = audit.target_id
        WHERE reservation.purpose = 'upload'
          AND audit.target_type = 'upload'
          AND audit.after_json->>'outcome' = 'cleanup_failed'
          AND audit.after_json->>'path' IS NOT NULL
        """
    )


def downgrade() -> None:
    """Drop the cleanup failure table."""
    op.drop_table("upload_cleanup_failures")
