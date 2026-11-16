"""Let a batch's receipt carry the destination intents of its planned-unit files.

A batch's planned-unit files bind under the batch's receipt, as a split's series do, so
the upload destination receipt trigger also accepts a ``source_files.batch`` receipt with
a batch row for that job, unit and expected revision.

No row is written or rewritten, so alpha needs no corpus reload. Downgrade refuses while
any destination intent belongs to a batch.

Revision ID: batch_intents_20261116_01
Revises: source_file_batches_20261116_01
Create Date: 2026-11-16
"""

from alembic import op

revision = "batch_intents_20261116_01"
down_revision = "source_file_batches_20261116_01"
branch_labels = None
depends_on = None

_TABLE = "source_file_batch_files"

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

_BATCH_RECEIPT = """
                SELECT 1 FROM public.command_receipts receipt
                JOIN public.source_file_batch_files batch
                  ON batch.receipt_id=receipt.id AND batch.workspace_id=receipt.workspace_id
                WHERE receipt.id=NEW.receipt_id AND receipt.workspace_id=NEW.workspace_id
                  AND receipt.operation='source_files.batch'
                  AND receipt.result_kind='source_file_batch' AND receipt.result_id=receipt.id
                  AND receipt.status_code=201
                  AND batch.job_id=NEW.job_id AND batch.unit_id=NEW.unit_id
                  AND batch.expected_record_revision=NEW.expected_record_revision"""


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
    """Accept a batch's receipt for its planned-unit intents."""
    op.execute(
        _receipt_check(
            f"{_DESTINATION_RECEIPT}\n                UNION ALL{_SPLIT_RECEIPT}"
            f"\n                UNION ALL{_BATCH_RECEIPT}"
        )
    )


def downgrade() -> None:
    """Refuse while a batch owns a destination intent, then accept only the earlier receipts."""
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM public.ingestion_upload_destinations intent
                JOIN public.{_TABLE} batch ON batch.job_id=intent.job_id
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade while a batch owns an upload destination';
            END IF;
        END $$;
    """)
    op.execute(_receipt_check(f"{_DESTINATION_RECEIPT}\n                UNION ALL{_SPLIT_RECEIPT}"))
