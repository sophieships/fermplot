"""Record a staged file split into runs, one series each, under one command receipt.

One new table, ``source_file_split_series``: per series a split command reads, the label
its source's profile selects, its place in the command's rows, and the run, data source
and ingestion job the command created for it. The receipt belongs to the same workspace
through ``command_receipts (id, workspace_id)``, the source to the run and workspace
through ``data_sources (id, run_id, workspace_id)``, and the job to the source through
``ingestion_jobs (id, data_source_id)``. A deferred constraint trigger requires the
receipt to be a committed ``source_files.split`` whose result is the receipt itself, and
a row never changes once written.

A split may bind several series to planned units, of one study or several, under its one
receipt. ``ingestion_upload_destinations`` therefore names its receipt through the
receipt's per-experiment row, ``command_receipt_experiments (receipt_id, experiment_id,
workspace_id)``, which an ``experiments.upload_destination`` receipt has always written,
in place of the receipt's single ``experiment_id``. Its receipt trigger accepts either an
``experiments.upload_destination`` receipt whose result is the intent's job, as before, or
a ``source_files.split`` receipt with a split series row for that job.

No row is written or rewritten, so alpha needs no corpus reload. Downgrade refuses while
any destination intent belongs to a split, then restores the receipt key and trigger and
drops the table.

Revision ID: source_file_splits_20261115_01
Revises: source_profiles_20261115_01
Create Date: 2026-11-15
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "source_file_splits_20261115_01"
down_revision = "source_profiles_20261115_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_INTENT_RECEIPT_FK = "ingestion_upload_destinations_receipt_id_fkey"

_DESTINATION_RECEIPT = """
                SELECT 1 FROM public.command_receipts receipt
                WHERE receipt.id=NEW.receipt_id AND receipt.workspace_id=NEW.workspace_id
                  AND receipt.experiment_id=NEW.experiment_id
                  AND receipt.principal_id=NEW.principal_id
                  AND receipt.principal_type=NEW.principal_type
                  AND receipt.operation='experiments.upload_destination'
                  AND receipt.result_kind='ingestion_job' AND receipt.result_id=NEW.job_id
                  AND receipt.status_code=202"""

_SPLIT_RECEIPT = """
                SELECT 1 FROM public.command_receipts receipt
                JOIN public.source_file_split_series split
                  ON split.receipt_id=receipt.id AND split.workspace_id=receipt.workspace_id
                WHERE receipt.id=NEW.receipt_id AND receipt.workspace_id=NEW.workspace_id
                  AND receipt.principal_id=NEW.principal_id
                  AND receipt.principal_type=NEW.principal_type
                  AND receipt.operation='source_files.split'
                  AND receipt.result_kind='source_file_split' AND receipt.result_id=receipt.id
                  AND receipt.status_code=202
                  AND split.job_id=NEW.job_id AND split.run_id=NEW.run_id"""


def _receipt_check(accepted: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION public.fermplot_check_upload_destination_receipt()
        RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.ingestion_upload_destinations WHERE id=NEW.id)
               AND NOT EXISTS ({accepted}
            ) THEN
                RAISE EXCEPTION 'Upload destination must match its initiating receipt'
                    USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
    """


def upgrade() -> None:
    """Create the split series table and let a split's receipt carry destination intents."""
    op.create_table(
        "source_file_split_series",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("receipt_id", _UUID, nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("series", sa.String(255), nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("data_source_id", _UUID, nullable=False),
        sa.Column("job_id", _UUID, nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("receipt_id", "position", name="uq_source_file_split_series_position"),
        sa.UniqueConstraint("receipt_id", "series", name="uq_source_file_split_series_label"),
        sa.UniqueConstraint("receipt_id", "run_id", name="uq_source_file_split_series_run"),
        sa.UniqueConstraint("job_id", name="uq_source_file_split_series_job"),
        sa.CheckConstraint("position >= 0", name="chk_source_file_split_series_position"),
        sa.CheckConstraint(
            "char_length(series) > 0 AND series = btrim(series)",
            name="chk_source_file_split_series_label",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="source_file_split_series_receipt_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="source_file_split_series_source_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id", "data_source_id"],
            ["ingestion_jobs.id", "ingestion_jobs.data_source_id"],
            name="source_file_split_series_job_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.execute("""
        CREATE FUNCTION public.fermplot_immutable_split_series() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'A split series is immutable' USING ERRCODE='23514';
        END $$;
        CREATE TRIGGER trg_source_file_split_series_immutable
        BEFORE UPDATE ON public.source_file_split_series
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_immutable_split_series();

        CREATE FUNCTION public.fermplot_check_split_series_receipt() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.source_file_split_series WHERE id=NEW.id)
               AND NOT EXISTS (
                SELECT 1 FROM public.command_receipts receipt
                WHERE receipt.id=NEW.receipt_id AND receipt.workspace_id=NEW.workspace_id
                  AND receipt.operation='source_files.split'
                  AND receipt.result_kind='source_file_split' AND receipt.result_id=receipt.id
                  AND receipt.status_code=202
            ) THEN
                RAISE EXCEPTION 'A split series must match its split receipt'
                    USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_source_file_split_series_receipt
        AFTER INSERT ON public.source_file_split_series
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_check_split_series_receipt();
    """)
    op.drop_constraint(_INTENT_RECEIPT_FK, "ingestion_upload_destinations", type_="foreignkey")
    op.create_foreign_key(
        _INTENT_RECEIPT_FK,
        "ingestion_upload_destinations",
        "command_receipt_experiments",
        ["receipt_id", "experiment_id", "workspace_id"],
        ["receipt_id", "experiment_id", "workspace_id"],
        ondelete="CASCADE",
        deferrable=True,
        initially="DEFERRED",
    )
    op.execute(_receipt_check(f"{_DESTINATION_RECEIPT}\n                UNION ALL{_SPLIT_RECEIPT}"))


def downgrade() -> None:
    """Refuse while a split owns a destination intent, then restore the previous schema."""
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM public.ingestion_upload_destinations intent
                JOIN public.source_file_split_series split ON split.job_id=intent.job_id
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade while a split owns an upload destination';
            END IF;
        END $$;
    """)
    op.execute(_receipt_check(_DESTINATION_RECEIPT))
    op.drop_constraint(_INTENT_RECEIPT_FK, "ingestion_upload_destinations", type_="foreignkey")
    op.create_foreign_key(
        _INTENT_RECEIPT_FK,
        "ingestion_upload_destinations",
        "command_receipts",
        ["receipt_id", "experiment_id", "workspace_id"],
        ["id", "experiment_id", "workspace_id"],
        ondelete="CASCADE",
        deferrable=True,
        initially="DEFERRED",
    )
    op.drop_table("source_file_split_series")
    op.execute("""
        DROP FUNCTION public.fermplot_check_split_series_receipt();
        DROP FUNCTION public.fermplot_immutable_split_series();
    """)
