"""Separate stable physical samples from their source generation associations.

Revision ID: sample_imports_20260905_01
Revises: lease_token_20260904_01
Create Date: 2026-09-05
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "sample_imports_20260905_01"
down_revision = "lease_token_20260904_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Preserve sample identities and backfill their generation associations."""
    op.create_table(
        "sample_imports",
        sa.Column("sample_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("samples.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("ingestion_job_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("data_source_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
    )
    op.create_index("idx_sample_imports_ingestion_job_id", "sample_imports", ["ingestion_job_id"])
    op.create_index("idx_sample_imports_data_source_id", "sample_imports", ["data_source_id"])
    op.execute("""
        INSERT INTO sample_imports (sample_id, ingestion_job_id, data_source_id)
        SELECT samples.id, samples.ingestion_job_id, ingestion_jobs.data_source_id
        FROM samples JOIN ingestion_jobs ON ingestion_jobs.id = samples.ingestion_job_id
        UNION
        SELECT sample_id, ingestion_job_id, data_source_id FROM assay_results
        WHERE ingestion_job_id IS NOT NULL AND data_source_id IS NOT NULL
        ON CONFLICT DO NOTHING
    """)
    op.execute("""
        CREATE TRIGGER trg_data_sources_immutable_kind
        BEFORE UPDATE OF source_kind ON data_sources FOR EACH ROW
        EXECUTE FUNCTION fermplot_keep_lineage_identity('source_kind');
        CREATE FUNCTION fermplot_check_sample_import_lineage() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE sample_run uuid; source_run uuid; job_source uuid;
        BEGIN
            SELECT run_id INTO sample_run FROM samples WHERE id = NEW.sample_id
                FOR KEY SHARE;
            SELECT run_id INTO source_run FROM data_sources WHERE id = NEW.data_source_id
                FOR KEY SHARE;
            SELECT data_source_id INTO job_source FROM ingestion_jobs
                WHERE id = NEW.ingestion_job_id FOR KEY SHARE;
            IF sample_run IS DISTINCT FROM source_run
               OR job_source IS DISTINCT FROM NEW.data_source_id THEN
                RAISE EXCEPTION 'sample import lineage mismatch' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_sample_imports_lineage
        AFTER INSERT OR UPDATE ON sample_imports DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW EXECUTE FUNCTION fermplot_check_sample_import_lineage();
        CREATE TRIGGER trg_sample_imports_immutable_lineage BEFORE UPDATE ON sample_imports
        FOR EACH ROW EXECUTE FUNCTION fermplot_keep_lineage_identity(
            'sample_id', 'ingestion_job_id', 'data_source_id');
    """)


def downgrade() -> None:
    """Remove associations only for disposable migration-test databases."""
    op.drop_table("sample_imports")
    op.execute("DROP FUNCTION fermplot_check_sample_import_lineage()")
    op.execute("DROP TRIGGER trg_data_sources_immutable_kind ON data_sources")
