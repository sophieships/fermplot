"""Retain lifecycle milestones, labeled references and multi-parent command results.

Revision ID: study_lifecycle_20260905_01
Revises: scientific_catalog_20260905_01
Create Date: 2026-09-05
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

revision = "study_lifecycle_20260905_01"
down_revision = "scientific_catalog_20260905_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)


def _owner_columns():
    return (
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("experiment_id", _UUID, nullable=False),
    )


def _experiment_fk(table):
    return sa.ForeignKeyConstraint(
        ["experiment_id", "workspace_id"],
        ["experiments.id", "experiments.workspace_id"],
        name=f"{table}_experiment_id_fkey",
        ondelete="CASCADE",
    )


def _change_fk(table, column):
    return sa.ForeignKeyConstraint(
        [column, "experiment_id", "workspace_id"],
        [
            "experiment_changes.id",
            "experiment_changes.experiment_id",
            "experiment_changes.workspace_id",
        ],
        name=f"{table}_{column}_fkey",
        deferrable=True,
        initially="DEFERRED",
    )


def upgrade() -> None:
    """Add retained evidence without inferring any historical milestone timestamps."""
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        LOCK TABLE public.experiments, public.runs, public.command_receipts,
            public.experiment_changes IN SHARE ROW EXCLUSIVE MODE;
    """)
    for column in ("started_at", "completed_at", "archived_at"):
        op.add_column("experiments", sa.Column(column, _TIME, nullable=True))
    op.add_column("experiments", sa.Column("archived_from_status", sa.String(20), nullable=True))
    op.create_check_constraint(
        "chk_experiments_archived_from_status",
        "experiments",
        "archived_from_status IS NULL OR (status = 'archived' AND archived_from_status IN ('planned','active','completed'))",
    )
    _receipt_associations()
    _references()
    _completion_snapshots()
    _guards()


def _receipt_associations():
    op.add_column(
        "command_receipts", sa.Column("result_experiment_ids", ARRAY(_UUID), nullable=True)
    )
    op.create_unique_constraint(
        "uq_command_receipts_id_workspace", "command_receipts", ["id", "workspace_id"]
    )
    op.create_check_constraint(
        "chk_command_receipts_move_result",
        "command_receipts",
        "result_kind <> 'experiment_move' OR (result_id = id AND experiment_id IS NULL "
        "AND result_record_revision IS NULL AND result_context_revision IS NULL "
        "AND result_experiment_ids IS NOT NULL AND cardinality(result_experiment_ids) BETWEEN 1 AND 1000)",
    )
    op.create_table(
        "command_receipt_experiments",
        sa.Column("receipt_id", _UUID, primary_key=True),
        sa.Column("experiment_id", _UUID, primary_key=True),
        sa.Column("workspace_id", _UUID, primary_key=True),
        sa.Column("record_revision", sa.BigInteger, nullable=False),
        sa.Column("context_revision", sa.BigInteger, nullable=False),
        sa.CheckConstraint("record_revision >= 0", name="chk_receipt_experiments_record_revision"),
        sa.CheckConstraint(
            "context_revision >= 0", name="chk_receipt_experiments_context_revision"
        ),
        _experiment_fk("command_receipt_experiments"),
        sa.ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="command_receipt_experiments_receipt_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "idx_receipt_experiments_parent",
        "command_receipt_experiments",
        ["experiment_id", "workspace_id"],
    )
    op.execute("""
        INSERT INTO public.command_receipt_experiments
            (receipt_id,experiment_id,workspace_id,record_revision,context_revision)
        SELECT id,experiment_id,workspace_id,result_record_revision,result_context_revision
        FROM public.command_receipts WHERE result_kind = 'experiment';
        ALTER TABLE public.experiment_changes DROP CONSTRAINT experiment_changes_receipt_id_fkey;
        ALTER TABLE public.experiment_changes ADD CONSTRAINT experiment_changes_receipt_id_fkey
            FOREIGN KEY (receipt_id,experiment_id,workspace_id)
            REFERENCES public.command_receipt_experiments (receipt_id,experiment_id,workspace_id)
            DEFERRABLE INITIALLY DEFERRED;
    """)


def _references():
    op.create_table(
        "experiment_reference_runs",
        *_owner_columns(),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("added_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("added_change_id", _UUID, nullable=False),
        sa.Column("removed_at", _TIME, nullable=True),
        sa.Column("removed_change_id", _UUID, nullable=True),
        sa.CheckConstraint("char_length(btrim(label)) > 0", name="chk_reference_runs_label"),
        sa.CheckConstraint("position > 0", name="chk_reference_runs_position"),
        sa.CheckConstraint(
            "(removed_at IS NULL) = (removed_change_id IS NULL)",
            name="chk_reference_runs_removed_pair",
        ),
        _experiment_fk("experiment_reference_runs"),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="experiment_reference_runs_run_id_fkey",
            ondelete="NO ACTION",
        ),
        _change_fk("experiment_reference_runs", "added_change_id"),
        _change_fk("experiment_reference_runs", "removed_change_id"),
    )
    op.create_index(
        "uq_reference_runs_current",
        "experiment_reference_runs",
        ["experiment_id", "run_id"],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL"),
    )
    op.create_index(
        "idx_reference_runs_parent_order",
        "experiment_reference_runs",
        ["experiment_id", "position", "id"],
    )


def _completion_snapshots():
    op.create_table(
        "experiment_completion_snapshots",
        *_owner_columns(),
        sa.Column("record_revision", sa.BigInteger, nullable=False),
        sa.Column("context_revision", sa.BigInteger, nullable=False),
        sa.Column("conclusion", sa.Text, nullable=False),
        sa.Column("change_id", _UUID, nullable=False),
        sa.Column("receipt_id", _UUID, nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("actor_principal_id", _UUID, nullable=False),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("context_snapshot", JSONB, nullable=False),
        sa.Column("response_manifest", JSONB, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint(
            "experiment_id", "record_revision", name="uq_completion_snapshots_revision"
        ),
        sa.CheckConstraint(
            "record_revision > 0 AND context_revision >= 0",
            name="chk_completion_snapshots_revisions",
        ),
        sa.CheckConstraint(
            "char_length(btrim(conclusion)) BETWEEN 1 AND 20000",
            name="chk_completion_snapshots_conclusion",
        ),
        sa.CheckConstraint(
            "reason IS NULL OR char_length(btrim(reason)) BETWEEN 1 AND 2000",
            name="chk_completion_snapshots_reason",
        ),
        sa.CheckConstraint(
            "octet_length(context_snapshot::text) <= 8388608",
            name="chk_completion_snapshots_context_size",
        ),
        sa.CheckConstraint(
            "octet_length(response_manifest::text) <= 16777216",
            name="chk_completion_snapshots_manifest_size",
        ),
        sa.CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="chk_completion_snapshots_digest"),
        _experiment_fk("experiment_completion_snapshots"),
        _change_fk("experiment_completion_snapshots", "change_id"),
        sa.ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipt_experiments.receipt_id",
                "command_receipt_experiments.experiment_id",
                "command_receipt_experiments.workspace_id",
            ],
            name="experiment_completion_snapshots_receipt_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
    )


def _guards():
    op.execute("""
        CREATE TRIGGER trg_receipt_experiments_retained BEFORE DELETE ON public.command_receipt_experiments
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
        CREATE TRIGGER trg_receipt_experiments_immutable BEFORE UPDATE ON public.command_receipt_experiments
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_completion_snapshots_retained BEFORE DELETE ON public.experiment_completion_snapshots
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
        CREATE TRIGGER trg_completion_snapshots_immutable BEFORE UPDATE ON public.experiment_completion_snapshots
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_reference_runs_retained BEFORE DELETE ON public.experiment_reference_runs
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();

        CREATE FUNCTION public.fermplot_guard_reference_run_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.removed_at IS NOT NULL
                OR ROW(NEW.id,NEW.workspace_id,NEW.experiment_id,NEW.run_id,NEW.label,NEW.position,NEW.added_at,NEW.added_change_id)
                    IS DISTINCT FROM ROW(OLD.id,OLD.workspace_id,OLD.experiment_id,OLD.run_id,OLD.label,OLD.position,OLD.added_at,OLD.added_change_id)
                OR NEW.removed_at IS NULL THEN
                RAISE EXCEPTION 'reference identity and added evidence are immutable' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_reference_runs_history BEFORE UPDATE ON public.experiment_reference_runs
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_reference_run_history();

        CREATE FUNCTION public.fermplot_assert_reference_home(run_uuid uuid) RETURNS void LANGUAGE plpgsql AS $$
        DECLARE home_uuid uuid;
        BEGIN
            SELECT experiment_id INTO home_uuid FROM public.runs WHERE id=run_uuid FOR SHARE;
            IF home_uuid IS NOT NULL AND EXISTS (
                SELECT 1 FROM public.experiment_reference_runs
                WHERE run_id=run_uuid AND experiment_id=home_uuid AND removed_at IS NULL
            ) THEN
                RAISE EXCEPTION 'home execution cannot also be an active reference' USING ERRCODE = '23514';
            END IF;
        END $$;
        CREATE FUNCTION public.fermplot_check_reference_home() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM public.fermplot_assert_reference_home(NEW.run_id);
            RETURN NULL;
        END $$;
        CREATE FUNCTION public.fermplot_check_run_reference_home() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM public.fermplot_assert_reference_home(NEW.id);
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_reference_runs_home AFTER INSERT OR UPDATE ON public.experiment_reference_runs
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_reference_home();
        CREATE CONSTRAINT TRIGGER trg_runs_reference_home AFTER INSERT OR UPDATE OF experiment_id ON public.runs
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_run_reference_home();

        CREATE FUNCTION public.fermplot_assert_receipt_experiments(receipt_uuid uuid, require_original boolean DEFAULT false) RETURNS void LANGUAGE plpgsql AS $$
        DECLARE receipt_row record; expected_ids uuid[]; actual_ids uuid[];
        BEGIN
            SELECT * INTO receipt_row FROM public.command_receipts WHERE id=receipt_uuid;
            IF NOT FOUND OR receipt_row.result_kind NOT IN ('experiment','experiment_move') THEN RETURN; END IF;
            SELECT array_agg(experiment_id ORDER BY experiment_id) INTO actual_ids
                FROM public.command_receipt_experiments WHERE receipt_id=receipt_uuid;
            IF receipt_row.result_kind = 'experiment' THEN
                expected_ids := ARRAY[receipt_row.experiment_id];
                IF EXISTS (SELECT 1 FROM public.command_receipt_experiments
                    WHERE receipt_id=receipt_uuid AND ROW(record_revision,context_revision)
                    IS DISTINCT FROM ROW(receipt_row.result_record_revision,receipt_row.result_context_revision)) THEN
                    RAISE EXCEPTION 'ordinary receipt revisions must match its result association' USING ERRCODE='23514';
                END IF;
            ELSE
                IF receipt_row.result_experiment_ids IS DISTINCT FROM (
                    SELECT array_agg(DISTINCT value ORDER BY value)
                    FROM unnest(receipt_row.result_experiment_ids) value WHERE value IS NOT NULL
                ) THEN
                    RAISE EXCEPTION 'move receipt parent identities must be unique and sorted' USING ERRCODE='23514';
                END IF;
                SELECT array_agg(id ORDER BY id) INTO expected_ids FROM public.experiments
                    WHERE id=ANY(receipt_row.result_experiment_ids) AND workspace_id=receipt_row.workspace_id;
                IF require_original AND (expected_ids IS NULL OR cardinality(expected_ids) <> cardinality(receipt_row.result_experiment_ids)) THEN
                    RAISE EXCEPTION 'every original move parent must share the receipt workspace' USING ERRCODE='23514';
                END IF;
            END IF;
            IF actual_ids IS NULL OR actual_ids IS DISTINCT FROM expected_ids THEN
                RAISE EXCEPTION 'receipt must retain every surviving result parent' USING ERRCODE='23514';
            END IF;
        END $$;
        CREATE FUNCTION public.fermplot_check_receipt_experiments() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM public.fermplot_assert_receipt_experiments(NEW.id, true);
            RETURN NULL;
        END $$;
        CREATE FUNCTION public.fermplot_check_receipt_experiment_link() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM public.fermplot_assert_receipt_experiments(COALESCE(NEW.receipt_id,OLD.receipt_id));
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_command_receipts_experiments AFTER INSERT ON public.command_receipts
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_receipt_experiments();
        CREATE CONSTRAINT TRIGGER trg_receipt_experiments_correspondence AFTER INSERT OR DELETE ON public.command_receipt_experiments
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_receipt_experiment_link();
    """)


def downgrade() -> None:
    """Remove lifecycle storage after refusing multi-parent history that cannot be represented."""
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.command_receipts WHERE result_kind='experiment_move') THEN
                RAISE EXCEPTION 'multi-parent receipts prevent lifecycle downgrade';
            END IF;
        END $$;
        DROP TRIGGER trg_runs_reference_home ON public.runs;
        DROP TRIGGER trg_command_receipts_experiments ON public.command_receipts;
        DROP TABLE public.experiment_completion_snapshots;
        DROP TABLE public.experiment_reference_runs;
        ALTER TABLE public.experiment_changes DROP CONSTRAINT experiment_changes_receipt_id_fkey;
        ALTER TABLE public.experiment_changes ADD CONSTRAINT experiment_changes_receipt_id_fkey
            FOREIGN KEY (receipt_id,experiment_id,workspace_id)
            REFERENCES public.command_receipts (id,experiment_id,workspace_id) DEFERRABLE INITIALLY DEFERRED;
        DROP TABLE public.command_receipt_experiments;
        DROP FUNCTION public.fermplot_check_receipt_experiment_link();
        DROP FUNCTION public.fermplot_check_receipt_experiments();
        DROP FUNCTION public.fermplot_assert_receipt_experiments(uuid,boolean);
        DROP FUNCTION public.fermplot_check_run_reference_home();
        DROP FUNCTION public.fermplot_check_reference_home();
        DROP FUNCTION public.fermplot_assert_reference_home(uuid);
        DROP FUNCTION public.fermplot_guard_reference_run_history();
    """)
    op.drop_constraint("chk_command_receipts_move_result", "command_receipts")
    op.drop_constraint("uq_command_receipts_id_workspace", "command_receipts")
    op.drop_column("command_receipts", "result_experiment_ids")
    op.drop_constraint("chk_experiments_archived_from_status", "experiments")
    for column in ("started_at", "completed_at", "archived_at", "archived_from_status"):
        op.drop_column("experiments", column)
