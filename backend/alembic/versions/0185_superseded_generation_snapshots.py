"""Add superseded generation snapshot metadata columns to ``ingestion_jobs``.

Alpha needs no corpus reload. All columns are nullable so existing ingestion jobs and
un-superseded generations remain valid; a check constraint enforces all-or-nothing
atomicity across the five core snapshot fields.

Revision ID: superseded_snapshots_20261228
Revises: audit_change_reason_20261228
"""

import sqlalchemy as sa
from alembic import op

revision = "superseded_snapshots_20261228"
down_revision = "audit_change_reason_20261228"
branch_labels = None
depends_on = None

_FORMAT_CHECK = (
    "superseded_snapshot_format IS NULL OR superseded_snapshot_format = 'channel_jsonl_gz_v1'"
)
_SHA256_CHECK = (
    "superseded_snapshot_sha256 IS NULL OR superseded_snapshot_sha256 ~ '^[0-9a-f]{64}$'"
)
_BYTES_CHECK = "superseded_snapshot_bytes IS NULL OR superseded_snapshot_bytes >= 0"
_ROW_COUNT_CHECK = "superseded_snapshot_row_count IS NULL OR superseded_snapshot_row_count >= 0"
_ATOMIC_CHECK = (
    "(superseded_snapshot_storage_key IS NULL) = (superseded_snapshot_sha256 IS NULL) "
    "AND (superseded_snapshot_storage_key IS NULL) = (superseded_snapshot_bytes IS NULL) "
    "AND (superseded_snapshot_storage_key IS NULL) = (superseded_snapshot_row_count IS NULL) "
    "AND (superseded_snapshot_storage_key IS NULL) = (superseded_snapshot_format IS NULL)"
)


def upgrade() -> None:
    """Add superseded generation snapshot columns and check constraints to ``ingestion_jobs``."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "ingestion_jobs",
        sa.Column("superseded_snapshot_storage_key", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("superseded_snapshot_sha256", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("superseded_snapshot_bytes", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("superseded_snapshot_row_count", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("superseded_snapshot_format", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("superseded_snapshot_parser_version", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("superseded_snapshot_source_profile_revision", sa.Integer(), nullable=True),
    )
    op.create_check_constraint(
        "chk_ingestion_jobs_superseded_snapshot_format",
        "ingestion_jobs",
        _FORMAT_CHECK,
    )
    op.create_check_constraint(
        "chk_ingestion_jobs_superseded_snapshot_sha256",
        "ingestion_jobs",
        _SHA256_CHECK,
    )
    op.create_check_constraint(
        "chk_ingestion_jobs_superseded_snapshot_bytes",
        "ingestion_jobs",
        _BYTES_CHECK,
    )
    op.create_check_constraint(
        "chk_ingestion_jobs_superseded_snapshot_row_count",
        "ingestion_jobs",
        _ROW_COUNT_CHECK,
    )
    op.create_check_constraint(
        "chk_ingestion_jobs_superseded_snapshot_atomic",
        "ingestion_jobs",
        _ATOMIC_CHECK,
    )


def downgrade() -> None:
    """Drop superseded generation snapshot constraints and columns from ``ingestion_jobs``."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(
        "chk_ingestion_jobs_superseded_snapshot_atomic", "ingestion_jobs", type_="check"
    )
    op.drop_constraint(
        "chk_ingestion_jobs_superseded_snapshot_row_count", "ingestion_jobs", type_="check"
    )
    op.drop_constraint(
        "chk_ingestion_jobs_superseded_snapshot_bytes", "ingestion_jobs", type_="check"
    )
    op.drop_constraint(
        "chk_ingestion_jobs_superseded_snapshot_sha256", "ingestion_jobs", type_="check"
    )
    op.drop_constraint(
        "chk_ingestion_jobs_superseded_snapshot_format", "ingestion_jobs", type_="check"
    )
    op.drop_column("ingestion_jobs", "superseded_snapshot_source_profile_revision")
    op.drop_column("ingestion_jobs", "superseded_snapshot_parser_version")
    op.drop_column("ingestion_jobs", "superseded_snapshot_format")
    op.drop_column("ingestion_jobs", "superseded_snapshot_row_count")
    op.drop_column("ingestion_jobs", "superseded_snapshot_bytes")
    op.drop_column("ingestion_jobs", "superseded_snapshot_sha256")
    op.drop_column("ingestion_jobs", "superseded_snapshot_storage_key")
