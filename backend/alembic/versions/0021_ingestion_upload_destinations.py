"""Retain approved upload destinations and initiating authority until publication.

Revision ID: upload_destination_20260905_01
Revises: study_lifecycle_20260905_01
Create Date: 2026-09-05
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "upload_destination_20260905_01"
down_revision = "study_lifecycle_20260905_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_AUTHORITY_SHAPE = """
    (credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL
        AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL)
    OR (credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL
        AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL
        AND api_key_fingerprint ~ '^[0-9a-f]{64}$')
    OR (credential_kind = 'development' AND session_id IS NULL
        AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)
"""


def upgrade() -> None:
    """Add constrained intent rows without changing existing upload or source identities."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_unique_constraint(
        "uq_data_sources_id_run_workspace", "data_sources", ["id", "run_id", "workspace_id"]
    )
    op.create_unique_constraint(
        "uq_ingestion_jobs_id_source", "ingestion_jobs", ["id", "data_source_id"]
    )
    op.create_table(
        "ingestion_upload_destinations",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("job_id", _UUID, nullable=False),
        sa.Column("data_source_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("unit_id", _UUID, nullable=False),
        sa.Column("receipt_id", _UUID, nullable=False),
        sa.Column("expected_record_revision", sa.BigInteger(), nullable=False),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("job_id", name="uq_ingestion_upload_destinations_job"),
        sa.CheckConstraint(
            "expected_record_revision >= 0", name="chk_ingestion_upload_destinations_revision"
        ),
        sa.CheckConstraint(
            "principal_type IN ('user','service')",
            name="chk_ingestion_upload_destinations_principal",
        ),
        sa.CheckConstraint(_AUTHORITY_SHAPE, name="chk_ingestion_upload_destinations_authority"),
        sa.ForeignKeyConstraint(
            ["job_id", "data_source_id"],
            ["ingestion_jobs.id", "ingestion_jobs.data_source_id"],
            name="ingestion_upload_destinations_job_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="ingestion_upload_destinations_source_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="ingestion_upload_destinations_unit_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipts.id",
                "command_receipts.experiment_id",
                "command_receipts.workspace_id",
            ],
            name="ingestion_upload_destinations_receipt_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "idx_ingestion_upload_destinations_workspace",
        "ingestion_upload_destinations",
        ["workspace_id", "experiment_id"],
    )
    op.execute("""
        CREATE FUNCTION public.fermplot_immutable_upload_destination() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'Queued upload destination is immutable' USING ERRCODE='23514';
        END $$;
        CREATE TRIGGER trg_ingestion_upload_destinations_immutable
        BEFORE UPDATE ON public.ingestion_upload_destinations
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_immutable_upload_destination();

        CREATE FUNCTION public.fermplot_immutable_job_destination() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF (OLD.step_details #> '{worker,destination_intent_id}') IS DISTINCT FROM
               (NEW.step_details #> '{worker,destination_intent_id}') THEN
                RAISE EXCEPTION 'Queued upload destination marker is immutable' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_ingestion_jobs_immutable_destination
        BEFORE UPDATE OF step_details ON public.ingestion_jobs
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_immutable_job_destination();

        CREATE FUNCTION public.fermplot_check_upload_destination_marker() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM public.ingestion_jobs job WHERE job.id=NEW.job_id
                AND job.step_details #>> '{worker,destination_intent_id}' = NEW.id::text) THEN
                RAISE EXCEPTION 'Upload destination must match its queued marker' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_ingestion_upload_destinations_marker
        BEFORE INSERT ON public.ingestion_upload_destinations
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_upload_destination_marker();

        CREATE FUNCTION public.fermplot_check_upload_destination_receipt() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.ingestion_upload_destinations WHERE id=NEW.id)
               AND NOT EXISTS (
                SELECT 1 FROM public.command_receipts receipt
                WHERE receipt.id=NEW.receipt_id AND receipt.workspace_id=NEW.workspace_id
                  AND receipt.experiment_id=NEW.experiment_id
                  AND receipt.principal_id=NEW.principal_id
                  AND receipt.principal_type=NEW.principal_type
                  AND receipt.operation='experiments.upload_destination'
                  AND receipt.result_kind='ingestion_job' AND receipt.result_id=NEW.job_id
                  AND receipt.status_code=202
            ) THEN
                RAISE EXCEPTION 'Upload destination must match its initiating receipt'
                    USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_ingestion_upload_destinations_receipt
        AFTER INSERT ON public.ingestion_upload_destinations
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_check_upload_destination_receipt();
    """)


def downgrade() -> None:
    """Refuse to discard accepted destination commands while any intent remains."""
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.ingestion_upload_destinations) THEN
                RAISE EXCEPTION 'Cannot downgrade retained upload destinations';
            END IF;
        END $$;
        DROP TRIGGER trg_ingestion_jobs_immutable_destination ON public.ingestion_jobs;
        DROP TABLE public.ingestion_upload_destinations;
        DROP FUNCTION public.fermplot_check_upload_destination_receipt();
        DROP FUNCTION public.fermplot_check_upload_destination_marker();
        DROP FUNCTION public.fermplot_immutable_job_destination();
        DROP FUNCTION public.fermplot_immutable_upload_destination();
    """)
    op.drop_constraint("uq_ingestion_jobs_id_source", "ingestion_jobs")
    op.drop_constraint("uq_data_sources_id_run_workspace", "data_sources")
