"""Add replay-safe generation lineage and audit event identities.

Revision ID: ingestion_lineage_20260829_01
Revises: ingestion_job_leases_20260829_01
Create Date: 2026-08-29

The downgrade exists for disposable migration tests. A durable database is
recovered from backup rather than rolled back through schema history.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "ingestion_lineage_20260829_01"
down_revision = "ingestion_job_leases_20260829_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Attach generation IDs to derived rows and unique worker audit events."""
    for table in ("measurements", "samples", "assay_results"):
        op.add_column(
            table,
            sa.Column("ingestion_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            f"{table}_ingestion_job_id_fkey",
            table,
            "ingestion_jobs",
            ["ingestion_job_id"],
            ["id"],
            ondelete="SET NULL",
        )

    op.execute(
        """
        UPDATE measurements AS curated
        SET ingestion_job_id = normalized.job_id
        FROM measurements_normalized AS normalized
        WHERE curated.normalized_measurement_id = normalized.id
          AND curated.ingestion_job_id IS NULL
        """
    )
    op.create_index(
        "idx_measurements_ingestion_job_id", "measurements", ["ingestion_job_id"]
    )
    op.create_index(
        "idx_samples_ingestion_job_id", "samples", ["ingestion_job_id"]
    )
    op.create_index(
        "idx_assay_results_ingestion_job_id",
        "assay_results",
        ["ingestion_job_id"],
    )
    op.create_index(
        "uq_measurements_raw_generation_row",
        "measurements_raw",
        ["job_id", "row_index", "column_name"],
        unique=True,
    )
    op.create_index(
        "uq_measurements_normalized_generation_raw",
        "measurements_normalized",
        ["job_id", "raw_measurement_id"],
        unique=True,
    )
    op.create_index(
        "uq_measurements_generation_normalized",
        "measurements",
        ["ingestion_job_id", "normalized_measurement_id"],
        unique=True,
        postgresql_where=sa.text(
            "ingestion_job_id IS NOT NULL AND normalized_measurement_id IS NOT NULL"
        ),
    )
    op.create_index(
        "uq_samples_generation_code",
        "samples",
        ["ingestion_job_id", "sample_code"],
        unique=True,
        postgresql_where=sa.text("ingestion_job_id IS NOT NULL"),
    )
    op.create_index(
        "uq_assay_results_generation_identity",
        "assay_results",
        ["ingestion_job_id", "sample_id", "measurement_type_id"],
        unique=True,
        postgresql_where=sa.text("ingestion_job_id IS NOT NULL"),
    )

    op.add_column(
        "audit_logs", sa.Column("idempotency_key", sa.String(160), nullable=True)
    )
    op.create_table(
        "audit_idempotency_keys",
        sa.Column("idempotency_key", sa.String(160), primary_key=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index(
        "idx_audit_logs_idempotency_key",
        "audit_logs",
        ["idempotency_key"],
    )


def downgrade() -> None:
    """Remove generation lineage from a disposable database."""
    op.drop_index("idx_audit_logs_idempotency_key", table_name="audit_logs")
    op.drop_table("audit_idempotency_keys")
    op.drop_column("audit_logs", "idempotency_key")
    for index, table in (
        ("uq_assay_results_generation_identity", "assay_results"),
        ("uq_samples_generation_code", "samples"),
        ("uq_measurements_generation_normalized", "measurements"),
        ("uq_measurements_normalized_generation_raw", "measurements_normalized"),
        ("uq_measurements_raw_generation_row", "measurements_raw"),
        ("idx_assay_results_ingestion_job_id", "assay_results"),
        ("idx_samples_ingestion_job_id", "samples"),
        ("idx_measurements_ingestion_job_id", "measurements"),
    ):
        op.drop_index(index, table_name=table)
    for table in ("assay_results", "samples", "measurements"):
        op.drop_constraint(
            f"{table}_ingestion_job_id_fkey", table, type_="foreignkey"
        )
        op.drop_column(table, "ingestion_job_id")
