"""Record batches of staged files to ingest, each file with its one place and outcome.

One new table, ``source_file_batch_files``: per staged file a batch command names, its
position in the command's rows, the revision it is read under, its zone, and the one place
it goes (``run``, an existing run; ``unit``, a planned unit at the study revision the
command saw; ``new_run``, a new run's name; none for a duplicate), then what became of it:
queued with its data source and job, skipped as a duplicate, or refused, each with its
code. The receipt, revision, run, unit and source belong to the same workspace through
their composite keys, and the job to the source through ``ingestion_jobs (id,
data_source_id)``. Deleting a row's run, unit or study clears that reference and keeps
the row and its place, so ingest refuses it; deleting its data source or job deletes it.
A deferred constraint trigger requires, at insert, the receipt to be a committed
``source_files.batch`` whose result is the receipt itself, the staged file to be in the
row's workspace, and a ``run`` or ``unit`` row to name its target. The plan never changes
except that a deleted target's reference becomes null, and the outcome is written once.

No existing row is written or rewritten, so alpha needs no corpus reload.

Revision ID: source_file_batches_20261116_01
Revises: drop_legacy_analysis_20261116_01
Create Date: 2026-11-16
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "source_file_batches_20261116_01"
down_revision = "drop_legacy_analysis_20261116_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TABLE = "source_file_batch_files"
_UNGUARDED_COLUMNS = (
    "ARRAY['outcome', 'code', 'data_source_id', 'job_id', 'run_id', 'unit_id', 'experiment_id']"
)
_PLACE_CHECK = (
    "CASE place "
    "WHEN 'run' THEN "
    "num_nonnulls(unit_id, experiment_id, expected_record_revision, new_run_name) = 0 "
    "WHEN 'unit' THEN num_nonnulls(run_id, new_run_name) = 0 "
    "AND expected_record_revision IS NOT NULL AND (unit_id IS NULL) = (experiment_id IS NULL) "
    "WHEN 'new_run' THEN "
    "num_nonnulls(run_id, unit_id, experiment_id, expected_record_revision) = 0 "
    "AND new_run_name IS NOT NULL AND char_length(new_run_name) > 0 "
    "AND new_run_name = btrim(new_run_name) "
    "ELSE place IS NULL "
    "AND num_nonnulls(run_id, unit_id, experiment_id, expected_record_revision, new_run_name) = 0 "
    "END"
)
_OUTCOME_CHECK = (
    "CASE "
    "WHEN outcome = 'queued' THEN "
    "code IS NULL AND data_source_id IS NOT NULL AND job_id IS NOT NULL "
    "WHEN outcome IN ('skipped', 'refused') THEN "
    "code IS NOT NULL AND data_source_id IS NULL AND job_id IS NULL "
    "ELSE outcome IS NULL AND num_nonnulls(code, data_source_id, job_id) = 0 "
    "AND place IS NOT NULL "
    "END"
)


def _same_workspace(
    columns: list[str], table: str, keys: list[str], ondelete: str = "CASCADE"
) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [*columns, "workspace_id"],
        [f"{table}.{key}" for key in (*keys, "workspace_id")],
        name=f"{_TABLE}_{columns[0]}_fkey",
        ondelete=ondelete,
    )


def upgrade() -> None:
    """Add the batch table and its guards."""
    op.create_table(
        _TABLE,
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("receipt_id", _UUID, nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("source_file_id", _UUID, nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("source_profile_revision_id", _UUID, nullable=False),
        sa.Column("timezone", sa.String(64)),
        sa.Column("place", sa.String(16)),
        sa.Column("run_id", _UUID),
        sa.Column("experiment_id", _UUID),
        sa.Column("unit_id", _UUID),
        sa.Column("expected_record_revision", sa.Integer()),
        sa.Column("new_run_name", sa.String(255)),
        sa.Column("outcome", sa.String(16)),
        sa.Column("code", sa.String(64)),
        sa.Column("data_source_id", _UUID),
        sa.Column("job_id", _UUID),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("receipt_id", "position", name=f"uq_{_TABLE}_position"),
        sa.UniqueConstraint("receipt_id", "source_file_id", name=f"uq_{_TABLE}_source_file"),
        sa.UniqueConstraint("job_id", name=f"uq_{_TABLE}_job"),
        sa.CheckConstraint("position >= 0", name=f"chk_{_TABLE}_position"),
        sa.CheckConstraint(_PLACE_CHECK, name=f"chk_{_TABLE}_place"),
        sa.CheckConstraint(_OUTCOME_CHECK, name=f"chk_{_TABLE}_outcome"),
        sa.ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name=f"{_TABLE}_receipt_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        _same_workspace(["source_profile_revision_id"], "source_profile_revisions", ["id"]),
        _same_workspace(["run_id"], "runs", ["id"], "SET NULL (run_id)"),
        _same_workspace(
            ["unit_id", "experiment_id"],
            "experiment_design_units",
            ["id", "experiment_id"],
            "SET NULL (unit_id, experiment_id)",
        ),
        _same_workspace(["data_source_id"], "data_sources", ["id"]),
        sa.ForeignKeyConstraint(
            ["job_id", "data_source_id"],
            ["ingestion_jobs.id", "ingestion_jobs.data_source_id"],
            name=f"{_TABLE}_job_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.execute(f"""
        CREATE FUNCTION public.fermplot_guard_batch_file() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF to_jsonb(NEW) - {_UNGUARDED_COLUMNS} <> to_jsonb(OLD) - {_UNGUARDED_COLUMNS}
               OR (NEW.run_id IS NOT NULL AND NEW.run_id IS DISTINCT FROM OLD.run_id)
               OR (NEW.unit_id IS NOT NULL AND NEW.unit_id IS DISTINCT FROM OLD.unit_id)
               OR (NEW.experiment_id IS NOT NULL
                   AND NEW.experiment_id IS DISTINCT FROM OLD.experiment_id)
               OR (OLD.outcome IS NOT NULL
                   AND ROW(NEW.outcome, NEW.code, NEW.data_source_id, NEW.job_id)
                       IS DISTINCT FROM ROW(OLD.outcome, OLD.code, OLD.data_source_id, OLD.job_id))
            THEN
                RAISE EXCEPTION 'A batch file keeps its plan and its first outcome'
                    USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_{_TABLE}_guard
        BEFORE UPDATE ON public.{_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_batch_file();

        CREATE FUNCTION public.fermplot_check_batch_file_lineage() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM public.{_TABLE} WHERE id=NEW.id) THEN
                RETURN NULL;
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM public.command_receipts receipt
                WHERE receipt.id=NEW.receipt_id AND receipt.workspace_id=NEW.workspace_id
                  AND receipt.operation='source_files.batch'
                  AND receipt.result_kind='source_file_batch' AND receipt.result_id=receipt.id
                  AND receipt.status_code=201
            ) THEN
                RAISE EXCEPTION 'A batch file must match its batch receipt'
                    USING ERRCODE='23514';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM public.staged_source_files staged
                WHERE staged.id=NEW.source_file_id AND staged.workspace_id=NEW.workspace_id
            ) THEN
                RAISE EXCEPTION 'A batch file must name a staged file of its workspace'
                    USING ERRCODE='23514';
            END IF;
            IF (NEW.place = 'run' AND NEW.run_id IS NULL)
               OR (NEW.place = 'unit' AND NEW.unit_id IS NULL) THEN
                RAISE EXCEPTION 'A batch file must name its run or unit when planned'
                    USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_{_TABLE}_lineage
        AFTER INSERT ON public.{_TABLE}
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_check_batch_file_lineage();
    """)


def downgrade() -> None:
    """Drop the batch table and its guards."""
    op.drop_table(_TABLE)
    op.execute("""
        DROP FUNCTION public.fermplot_check_batch_file_lineage();
        DROP FUNCTION public.fermplot_guard_batch_file();
    """)
