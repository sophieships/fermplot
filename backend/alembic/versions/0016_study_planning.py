"""Study planning: experiment lifecycle, design units, factors, conditions, history, receipts.

Revision ID: study_planning_20260905_01
Revises: sample_imports_20260905_01
Create Date: 2026-09-05

Existing experiments keep their identity, home links, metadata and status. A status
outside the lifecycle vocabulary is moved verbatim into ``legacy_status`` and the row
becomes the visible ``legacy`` compatibility state; an admin classifies it before it can
be edited. Existing rows get ``experiment_type = 'unknown'`` and revisions ``0``; no owner,
program, role, condition or timestamp is inferred. One unclassified design unit is
backfilled per existing home run in ``created_at, id`` order, archived runs included, and
each such binding gets an open interval whose ``bound_at`` is null because the time it was
made is not known.

``experiment_design_units`` and ``runs`` are checked from both sides so a run's home and
its unit binding cannot disagree, whichever row a transaction touches first. The unit
side takes ``FOR SHARE`` on the run row, and the run side ``FOR SHARE`` on the unit row,
because a plain ``UPDATE runs SET experiment_id`` holds ``FOR NO KEY UPDATE``, which
``FOR KEY SHARE`` would not wait for.
"""

import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "study_planning_20260905_01"
down_revision = "sample_imports_20260905_01"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_LIFECYCLE = ("planned", "active", "completed", "archived", "legacy")
_TYPES = (
    "process_development",
    "optimization",
    "characterization",
    "comparison",
    "other",
    "unknown",
)
_SAMPLE_ROLES = ("treatment", "control", "blank", "unclassified")
_DESIGN_ROLES = ("factorial", "center_point", "validation", "unspecified")
_REPLICATE_KINDS = ("biological", "technical", "unspecified")
_FACTOR_KINDS = ("numeric", "categorical")
_CONDITION_KINDS = ("planned", "recorded")
_AUDIT_TARGET_TYPES_BEFORE = (
    "access_request",
    "assay_result",
    "curation_action",
    "data_source",
    "derived_metric",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_quality_rules",
    "metric_mapping",
    "process_phase",
    "run",
    "run_event",
    "sample",
    "upload",
    "user",
)
_AUDIT_TARGET_TYPES_AFTER = (
    _AUDIT_TARGET_TYPES_BEFORE[:5] + ("experiment",) + _AUDIT_TARGET_TYPES_BEFORE[5:]
)

_UUID = postgresql.UUID(as_uuid=True)
_TIMESTAMP = sa.TIMESTAMP(timezone=True)
_NOW = sa.text("CURRENT_TIMESTAMP")
_UUID_DEFAULT = sa.text("uuid_generate_v4()")


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _uuid_pk() -> sa.Column:
    return sa.Column("id", _UUID, primary_key=True, server_default=_UUID_DEFAULT)


def _workspace_owner() -> sa.Column:
    return sa.Column(
        "workspace_id", _UUID, sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )


def _created_at() -> sa.Column:
    return sa.Column("created_at", _TIMESTAMP, nullable=False, server_default=_NOW)


def _updated_at() -> sa.Column:
    return sa.Column("updated_at", _TIMESTAMP, nullable=False, server_default=_NOW)


def _experiment_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["experiment_id", "workspace_id"],
        ["experiments.id", "experiments.workspace_id"],
        name=f"{table}_experiment_id_fkey",
        ondelete="CASCADE",
    )


def _change_fk(table: str, column: str) -> str:
    """Return a same-experiment history FK allowing atomic parent cleanup."""
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_fkey"
        f" FOREIGN KEY ({column}, experiment_id, workspace_id)"
        " REFERENCES experiment_changes (id, experiment_id, workspace_id)"
        " ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED"
    )


def _replace_audit_target_types(values: tuple[str, ...]) -> None:
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
    )


def _extend_experiments() -> None:
    op.create_unique_constraint(
        "uq_workspace_memberships_id_workspace", "workspace_memberships", ["id", "workspace_id"]
    )
    op.add_column("experiments", sa.Column("legacy_status", sa.String(20), nullable=True))
    op.add_column("experiments", sa.Column("experiment_type", sa.String(30), nullable=True))
    op.add_column("experiments", sa.Column("program", sa.String(120), nullable=True))
    op.add_column("experiments", sa.Column("owner_membership_id", _UUID, nullable=True))
    op.add_column("experiments", sa.Column("predecessor_id", _UUID, nullable=True))
    op.add_column(
        "experiments",
        sa.Column("record_revision", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "experiments",
        sa.Column("context_revision", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.execute("UPDATE experiments SET experiment_type = 'unknown'")
    op.alter_column("experiments", "experiment_type", nullable=False, server_default="unknown")
    folded = (
        op.get_bind()
        .execute(
            sa.text(
                "UPDATE experiments SET legacy_status = status, status = 'legacy'"
                f" WHERE status NOT IN ({_quoted(_LIFECYCLE[:-1])})"
            )
        )
        .rowcount
    )
    if folded:
        logger.warning(
            "Study planning: moved %d experiment status value(s) outside the lifecycle"
            " vocabulary into legacy_status",
            folded,
        )
    op.create_check_constraint(
        "chk_experiments_status", "experiments", f"status IN ({_quoted(_LIFECYCLE)})"
    )
    op.create_check_constraint(
        "chk_experiments_legacy_status",
        "experiments",
        "(status = 'legacy') = (legacy_status IS NOT NULL)",
    )
    op.create_check_constraint(
        "chk_experiments_experiment_type",
        "experiments",
        f"experiment_type IN ({_quoted(_TYPES)})",
    )
    op.create_check_constraint(
        "chk_experiments_record_revision_nonnegative", "experiments", "record_revision >= 0"
    )
    op.create_check_constraint(
        "chk_experiments_context_revision_nonnegative", "experiments", "context_revision >= 0"
    )
    op.create_check_constraint(
        "chk_experiments_predecessor_not_self",
        "experiments",
        "predecessor_id IS NULL OR predecessor_id <> id",
    )
    op.execute(
        "ALTER TABLE experiments ADD CONSTRAINT experiments_owner_membership_id_fkey"
        " FOREIGN KEY (owner_membership_id, workspace_id)"
        " REFERENCES workspace_memberships (id, workspace_id)"
        " ON DELETE SET NULL (owner_membership_id)"
    )
    op.execute(
        "ALTER TABLE experiments ADD CONSTRAINT experiments_predecessor_id_fkey"
        " FOREIGN KEY (predecessor_id, workspace_id)"
        " REFERENCES experiments (id, workspace_id)"
        " ON DELETE SET NULL (predecessor_id)"
    )
    op.create_index(
        "idx_experiments_workspace_created_id",
        "experiments",
        ["workspace_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "idx_experiments_workspace_status_created",
        "experiments",
        ["workspace_id", "status", sa.text("created_at DESC"), sa.text("id DESC")],
    )


def _create_planning_tables() -> None:
    op.create_table(
        "command_receipts",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("operation", sa.String(60), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status_code", sa.SmallInteger, nullable=False),
        sa.Column("result_kind", sa.String(30), nullable=False),
        sa.Column("result_id", _UUID, nullable=True),
        sa.Column("result_record_revision", sa.BigInteger, nullable=True),
        sa.Column("result_context_revision", sa.BigInteger, nullable=True),
        sa.Column("experiment_id", _UUID, nullable=True),
        sa.Column("committed_at", _TIMESTAMP, nullable=False, server_default=_NOW),
        sa.UniqueConstraint(
            "workspace_id",
            "principal_id",
            "operation",
            "idempotency_key",
            name="uq_command_receipts_scope_key",
        ),
        sa.UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_command_receipts_id_experiment_workspace",
        ),
        sa.CheckConstraint(
            "principal_type IN ('user', 'service')", name="chk_command_receipts_principal_type"
        ),
        sa.CheckConstraint(
            "status_code BETWEEN 200 AND 299", name="chk_command_receipts_status_code"
        ),
        sa.CheckConstraint(
            "result_kind <> 'experiment' OR (experiment_id IS NOT NULL AND result_id = experiment_id)",
            name="chk_command_receipts_experiment_result",
        ),
        _experiment_fk("command_receipts"),
    )

    op.create_table(
        "experiment_changes",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("operation", sa.String(60), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("actor_principal_id", _UUID, nullable=True),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column("receipt_id", _UUID, nullable=True),
        sa.Column("before_snapshot", postgresql.JSONB, nullable=True),
        sa.Column("after_snapshot", postgresql.JSONB, nullable=False),
        sa.Column("record_revision", sa.BigInteger, nullable=False),
        sa.Column("context_revision", sa.BigInteger, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("audit_log_id", sa.BigInteger, nullable=True),
        _created_at(),
        sa.UniqueConstraint(
            "experiment_id", "record_revision", name="uq_experiment_changes_experiment_revision"
        ),
        sa.UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_experiment_changes_id_experiment_workspace",
        ),
        sa.CheckConstraint(
            "record_revision > 0", name="chk_experiment_changes_record_revision_positive"
        ),
        sa.CheckConstraint(
            "context_revision >= 0", name="chk_experiment_changes_context_revision_nonnegative"
        ),
        sa.CheckConstraint("char_length(digest) = 64", name="chk_experiment_changes_digest_length"),
        _experiment_fk("experiment_changes"),
    )
    op.execute(
        "ALTER TABLE experiment_changes ADD CONSTRAINT experiment_changes_receipt_id_fkey"
        " FOREIGN KEY (receipt_id, experiment_id, workspace_id)"
        " REFERENCES command_receipts (id, experiment_id, workspace_id)"
        " ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED"
    )
    op.create_index(
        "idx_experiment_changes_experiment_created",
        "experiment_changes",
        ["experiment_id", "created_at"],
    )

    op.create_table(
        "experiment_design_units",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("current_run_id", _UUID, nullable=True),
        sa.Column("label", sa.String(120), nullable=True),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("sample_role", sa.String(20), nullable=False, server_default="unclassified"),
        sa.Column("design_role", sa.String(20), nullable=False, server_default="unspecified"),
        sa.Column("replicate_kind", sa.String(20), nullable=False, server_default="unspecified"),
        sa.Column("block_label", sa.String(120), nullable=True),
        sa.Column("replicate_group", sa.String(120), nullable=True),
        sa.Column("placement", sa.String(120), nullable=True),
        sa.Column("note", sa.Text, nullable=True),
        sa.Column("retired_at", _TIMESTAMP, nullable=True),
        _created_at(),
        _updated_at(),
        sa.UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_experiment_design_units_id_experiment_workspace",
        ),
        sa.CheckConstraint(
            f"sample_role IN ({_quoted(_SAMPLE_ROLES)})",
            name="chk_experiment_design_units_sample_role",
        ),
        sa.CheckConstraint(
            f"design_role IN ({_quoted(_DESIGN_ROLES)})",
            name="chk_experiment_design_units_design_role",
        ),
        sa.CheckConstraint(
            f"replicate_kind IN ({_quoted(_REPLICATE_KINDS)})",
            name="chk_experiment_design_units_replicate_kind",
        ),
        sa.CheckConstraint("position > 0", name="chk_experiment_design_units_position_positive"),
        sa.CheckConstraint(
            "retired_at IS NULL OR current_run_id IS NULL",
            name="chk_experiment_design_units_retired_unbound",
        ),
        _experiment_fk("experiment_design_units"),
    )
    op.execute(
        "ALTER TABLE experiment_design_units"
        " ADD CONSTRAINT experiment_design_units_current_run_id_fkey"
        " FOREIGN KEY (current_run_id, workspace_id)"
        " REFERENCES runs (id, workspace_id) ON DELETE SET NULL (current_run_id)"
    )
    op.create_index(
        "uq_experiment_design_units_current_run",
        "experiment_design_units",
        ["current_run_id"],
        unique=True,
        postgresql_where=sa.text("current_run_id IS NOT NULL"),
    )
    op.create_index(
        "uq_experiment_design_units_active_placement",
        "experiment_design_units",
        ["experiment_id", "placement"],
        unique=True,
        postgresql_where=sa.text("retired_at IS NULL AND placement IS NOT NULL"),
    )
    op.create_index(
        "idx_experiment_design_units_experiment_position",
        "experiment_design_units",
        ["experiment_id", "position"],
    )

    op.create_table(
        "experiment_unit_bindings",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("unit_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("bound_at", _TIMESTAMP, nullable=True),
        sa.Column("unbound_at", _TIMESTAMP, nullable=True),
        sa.Column("bound_change_id", _UUID, nullable=True),
        sa.Column("unbound_change_id", _UUID, nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "unbound_at IS NULL OR bound_at IS NULL OR unbound_at >= bound_at",
            name="chk_experiment_unit_bindings_interval",
        ),
        sa.CheckConstraint(
            "(unbound_at IS NULL) = (unbound_change_id IS NULL)",
            name="chk_experiment_unit_bindings_unbound_change",
        ),
        sa.CheckConstraint(
            "bound_at IS NOT NULL OR bound_change_id IS NULL",
            name="chk_experiment_unit_bindings_bound_change",
        ),
        sa.ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="experiment_unit_bindings_unit_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="experiment_unit_bindings_run_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.execute(_change_fk("experiment_unit_bindings", "bound_change_id"))
    op.execute(_change_fk("experiment_unit_bindings", "unbound_change_id"))
    op.create_index(
        "uq_experiment_unit_bindings_open_unit",
        "experiment_unit_bindings",
        ["unit_id"],
        unique=True,
        postgresql_where=sa.text("unbound_at IS NULL"),
    )
    op.create_index(
        "uq_experiment_unit_bindings_open_run",
        "experiment_unit_bindings",
        ["run_id"],
        unique=True,
        postgresql_where=sa.text("unbound_at IS NULL"),
    )
    op.create_index("idx_experiment_unit_bindings_run_id", "experiment_unit_bindings", ["run_id"])

    op.create_table(
        "factor_definitions",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("retired_at", _TIMESTAMP, nullable=True),
        _created_at(),
        _updated_at(),
        sa.UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_factor_definitions_id_experiment_workspace",
        ),
        sa.CheckConstraint(
            f"kind IN ({_quoted(_FACTOR_KINDS)})", name="chk_factor_definitions_kind"
        ),
        sa.CheckConstraint("position > 0", name="chk_factor_definitions_position_positive"),
        _experiment_fk("factor_definitions"),
    )
    op.create_index(
        "uq_factor_definitions_active_name",
        "factor_definitions",
        ["experiment_id", "name"],
        unique=True,
        postgresql_where=sa.text("retired_at IS NULL"),
    )

    op.create_table(
        "factor_definition_versions",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("factor_id", _UUID, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("unit_id", _UUID, sa.ForeignKey("units.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("dimensionless", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("levels", postgresql.JSONB, nullable=True),
        sa.Column("change_id", _UUID, nullable=True),
        _created_at(),
        sa.UniqueConstraint(
            "factor_id", "version", name="uq_factor_definition_versions_factor_version"
        ),
        sa.UniqueConstraint(
            "id",
            "factor_id",
            "experiment_id",
            "workspace_id",
            name="uq_factor_definition_versions_id_factor_experiment_workspace",
        ),
        sa.CheckConstraint("version > 0", name="chk_factor_definition_versions_version_positive"),
        sa.CheckConstraint(
            f"kind IN ({_quoted(_FACTOR_KINDS)})", name="chk_factor_definition_versions_kind"
        ),
        sa.CheckConstraint(
            "(kind = 'numeric' AND (unit_id IS NULL) = dimensionless AND levels IS NULL) OR "
            "(kind = 'categorical' AND unit_id IS NULL AND NOT dimensionless "
            "AND levels IS NOT NULL)",
            name="chk_factor_definition_versions_kind_shape",
        ),
        sa.CheckConstraint(
            "levels IS NULL OR jsonb_typeof(levels) = 'array'",
            name="chk_factor_definition_versions_levels_array",
        ),
        sa.ForeignKeyConstraint(
            ["factor_id", "experiment_id", "workspace_id"],
            [
                "factor_definitions.id",
                "factor_definitions.experiment_id",
                "factor_definitions.workspace_id",
            ],
            name="factor_definition_versions_factor_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.execute(_change_fk("factor_definition_versions", "change_id"))

    op.create_table(
        "condition_assignments",
        _uuid_pk(),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("unit_id", _UUID, nullable=False),
        sa.Column("factor_id", _UUID, nullable=False),
        sa.Column("factor_version_id", _UUID, nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("value_numeric", sa.Numeric(), nullable=True),
        sa.Column("value_categorical", sa.String(120), nullable=True),
        sa.Column("provenance", sa.Text, nullable=True),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("actor_principal_id", _UUID, nullable=True),
        sa.Column("change_id", _UUID, nullable=False),
        sa.Column("superseded_at", _TIMESTAMP, nullable=True),
        sa.Column("superseded_by_change_id", _UUID, nullable=True),
        _created_at(),
        sa.CheckConstraint(
            f"kind IN ({_quoted(_CONDITION_KINDS)})", name="chk_condition_assignments_kind"
        ),
        sa.CheckConstraint(
            "(value_numeric IS NULL) <> (value_categorical IS NULL)",
            name="chk_condition_assignments_one_value",
        ),
        sa.CheckConstraint(
            "value_numeric IS NULL OR value_numeric NOT IN "
            "('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)",
            name="chk_condition_assignments_numeric_finite",
        ),
        sa.CheckConstraint(
            "value_numeric IS NULL OR (scale(value_numeric) <= 18 AND "
            "length(replace(abs(value_numeric)::text, '.', '')) <= 38)",
            name="chk_condition_assignments_numeric_precision",
        ),
        sa.CheckConstraint(
            "kind <> 'recorded' OR provenance IS NOT NULL",
            name="chk_condition_assignments_recorded_provenance",
        ),
        sa.CheckConstraint(
            "kind = 'recorded' OR (provenance IS NULL AND reason IS NULL)",
            name="chk_condition_assignments_planned_no_provenance",
        ),
        sa.CheckConstraint(
            "(superseded_at IS NULL) = (superseded_by_change_id IS NULL)",
            name="chk_condition_assignments_superseded_change",
        ),
        sa.ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="condition_assignments_unit_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["factor_version_id", "factor_id", "experiment_id", "workspace_id"],
            [
                "factor_definition_versions.id",
                "factor_definition_versions.factor_id",
                "factor_definition_versions.experiment_id",
                "factor_definition_versions.workspace_id",
            ],
            name="condition_assignments_factor_version_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.execute(_change_fk("condition_assignments", "change_id"))
    op.execute(_change_fk("condition_assignments", "superseded_by_change_id"))
    op.create_index(
        "uq_condition_assignments_current",
        "condition_assignments",
        ["unit_id", "factor_id", "kind"],
        unique=True,
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.create_index("idx_condition_assignments_factor_id", "condition_assignments", ["factor_id"])


def _backfill_design_units() -> None:
    units = (
        op.get_bind()
        .execute(
            sa.text(
                """
            INSERT INTO experiment_design_units
                (workspace_id, experiment_id, current_run_id, position)
            SELECT workspace_id, experiment_id, id,
                   row_number() OVER (PARTITION BY experiment_id ORDER BY created_at, id)
            FROM runs
            WHERE experiment_id IS NOT NULL
            """
            )
        )
        .rowcount
    )
    op.execute(
        """
        INSERT INTO experiment_unit_bindings (workspace_id, experiment_id, unit_id, run_id)
        SELECT workspace_id, experiment_id, id, current_run_id
        FROM experiment_design_units
        WHERE current_run_id IS NOT NULL
        """
    )
    logger.info("Study planning: backfilled %d design unit(s) from existing home runs", units)


def _create_triggers() -> None:
    op.execute(
        """
        CREATE FUNCTION public.fermplot_refuse_update() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME USING ERRCODE = '23514';
        END $$;

        CREATE FUNCTION public.fermplot_retain_experiment_history() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM 1 FROM public.experiments WHERE id = OLD.experiment_id FOR SHARE;
            IF FOUND THEN
                RAISE EXCEPTION '% history is retained with its experiment', TG_TABLE_NAME
                    USING ERRCODE = '23514';
            END IF;
            RETURN OLD;
        END $$;

        CREATE FUNCTION public.fermplot_check_factor_version_kind() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE parent_kind text;
        BEGIN
            SELECT kind INTO parent_kind FROM public.factor_definitions
                WHERE id = NEW.factor_id FOR SHARE;
            IF parent_kind IS DISTINCT FROM NEW.kind THEN
                RAISE EXCEPTION 'factor version kind differs from its parent'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;

        CREATE FUNCTION public.fermplot_check_design_unit_binding() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE run_home uuid;
        BEGIN
            IF NEW.current_run_id IS NULL THEN
                RETURN NULL;
            END IF;
            SELECT experiment_id INTO run_home FROM public.runs
                WHERE id = NEW.current_run_id FOR SHARE;
            IF NOT FOUND OR run_home IS DISTINCT FROM NEW.experiment_id THEN
                RAISE EXCEPTION 'design unit % binds a run whose home is not experiment %',
                    NEW.id, NEW.experiment_id USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;

        CREATE FUNCTION public.fermplot_check_run_home_binding() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE bound_experiment uuid;
        BEGIN
            SELECT experiment_id INTO bound_experiment FROM public.experiment_design_units
                WHERE current_run_id = NEW.id FOR SHARE;
            IF FOUND AND bound_experiment IS DISTINCT FROM NEW.experiment_id
               AND EXISTS (SELECT 1 FROM public.experiments WHERE id = bound_experiment) THEN
                RAISE EXCEPTION 'run % is bound to a design unit of experiment %',
                    NEW.id, bound_experiment USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;

        CREATE FUNCTION public.fermplot_check_condition_assignment_value() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE version_kind text; version_levels jsonb;
        BEGIN
            SELECT kind, levels INTO version_kind, version_levels
                FROM public.factor_definition_versions
                WHERE id = NEW.factor_version_id FOR KEY SHARE;
            IF version_kind = 'numeric' AND NEW.value_numeric IS NULL THEN
                RAISE EXCEPTION 'numeric factor version % requires value_numeric',
                    NEW.factor_version_id USING ERRCODE = '23514';
            END IF;
            IF version_kind = 'categorical' THEN
                IF NEW.value_categorical IS NULL THEN
                    RAISE EXCEPTION 'categorical factor version % requires value_categorical',
                        NEW.factor_version_id USING ERRCODE = '23514';
                END IF;
                IF NOT (version_levels ? NEW.value_categorical) THEN
                    RAISE EXCEPTION 'value % is not a declared level of factor version %',
                        NEW.value_categorical, NEW.factor_version_id USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NULL;
        END $$;

        CREATE TRIGGER trg_command_receipts_retained BEFORE DELETE ON command_receipts
        FOR EACH ROW EXECUTE FUNCTION fermplot_retain_experiment_history();
        CREATE TRIGGER trg_experiment_changes_retained BEFORE DELETE ON experiment_changes
        FOR EACH ROW EXECUTE FUNCTION fermplot_retain_experiment_history();
        CREATE TRIGGER trg_factor_definition_versions_retained
        BEFORE DELETE ON factor_definition_versions
        FOR EACH ROW EXECUTE FUNCTION fermplot_retain_experiment_history();
        CREATE TRIGGER trg_condition_assignments_retained BEFORE DELETE ON condition_assignments
        FOR EACH ROW EXECUTE FUNCTION fermplot_retain_experiment_history();
        CREATE TRIGGER trg_experiment_unit_bindings_retained
        BEFORE DELETE ON experiment_unit_bindings
        FOR EACH ROW EXECUTE FUNCTION fermplot_retain_experiment_history();
        CREATE CONSTRAINT TRIGGER trg_factor_definition_versions_kind
        AFTER INSERT ON factor_definition_versions DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW EXECUTE FUNCTION fermplot_check_factor_version_kind();

        CREATE TRIGGER trg_command_receipts_immutable BEFORE UPDATE ON command_receipts
        FOR EACH ROW EXECUTE FUNCTION fermplot_refuse_update();
        CREATE TRIGGER trg_experiment_changes_immutable BEFORE UPDATE ON experiment_changes
        FOR EACH ROW EXECUTE FUNCTION fermplot_refuse_update();
        CREATE TRIGGER trg_factor_definition_versions_immutable
        BEFORE UPDATE ON factor_definition_versions
        FOR EACH ROW EXECUTE FUNCTION fermplot_refuse_update();

        CREATE CONSTRAINT TRIGGER trg_experiment_design_units_binding
        AFTER INSERT OR UPDATE OF current_run_id, experiment_id ON experiment_design_units
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW EXECUTE FUNCTION fermplot_check_design_unit_binding();
        CREATE CONSTRAINT TRIGGER trg_runs_home_binding
        AFTER UPDATE OF experiment_id ON runs DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW EXECUTE FUNCTION fermplot_check_run_home_binding();
        CREATE CONSTRAINT TRIGGER trg_condition_assignments_value
        AFTER INSERT OR UPDATE ON condition_assignments DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW EXECUTE FUNCTION fermplot_check_condition_assignment_value();

        CREATE TRIGGER trg_experiment_design_units_immutable_lineage
        BEFORE UPDATE OF workspace_id, experiment_id ON experiment_design_units
        FOR EACH ROW EXECUTE FUNCTION fermplot_keep_lineage_identity(
            'workspace_id', 'experiment_id');
        CREATE TRIGGER trg_experiment_unit_bindings_immutable_lineage
        BEFORE UPDATE ON experiment_unit_bindings
        FOR EACH ROW EXECUTE FUNCTION fermplot_keep_lineage_identity(
            'id', 'created_at', 'workspace_id', 'experiment_id', 'unit_id', 'run_id', 'bound_at',
            'bound_change_id', '+unbound_at', '+unbound_change_id');
        CREATE TRIGGER trg_factor_definitions_immutable_lineage
        BEFORE UPDATE OF workspace_id, experiment_id, kind ON factor_definitions
        FOR EACH ROW EXECUTE FUNCTION fermplot_keep_lineage_identity(
            'workspace_id', 'experiment_id', 'kind');
        CREATE TRIGGER trg_condition_assignments_immutable_lineage
        BEFORE UPDATE ON condition_assignments
        FOR EACH ROW EXECUTE FUNCTION fermplot_keep_lineage_identity(
            'id', 'created_at', 'workspace_id', 'experiment_id', 'unit_id', 'factor_id', 'factor_version_id',
            'kind', 'value_numeric', 'value_categorical', 'provenance', 'reason',
            'actor_name', 'actor_principal_id', 'change_id',
            '+superseded_at', '+superseded_by_change_id');
        """
    )


def upgrade() -> None:
    """Add the planning schema, preserve existing experiments and backfill their units."""
    _extend_experiments()
    _replace_audit_target_types(_AUDIT_TARGET_TYPES_AFTER)
    _create_planning_tables()
    _backfill_design_units()
    _create_triggers()


def downgrade() -> None:
    """Remove the planning schema from a disposable migration-test database."""
    op.execute(
        """
        DROP TRIGGER trg_runs_home_binding ON runs;
        DROP TABLE condition_assignments;
        DROP TABLE factor_definition_versions;
        DROP TABLE factor_definitions;
        DROP TABLE experiment_unit_bindings;
        DROP TABLE experiment_design_units;
        DROP TABLE experiment_changes;
        DROP TABLE command_receipts;
        DROP FUNCTION fermplot_check_condition_assignment_value();
        DROP FUNCTION fermplot_check_run_home_binding();
        DROP FUNCTION fermplot_check_design_unit_binding();
        DROP FUNCTION fermplot_refuse_update();
        DROP FUNCTION fermplot_retain_experiment_history();
        DROP FUNCTION fermplot_check_factor_version_kind();
        """
    )
    _replace_audit_target_types(_AUDIT_TARGET_TYPES_BEFORE)
    op.drop_index("idx_experiments_workspace_status_created", table_name="experiments")
    op.drop_index("idx_experiments_workspace_created_id", table_name="experiments")
    op.drop_constraint("experiments_predecessor_id_fkey", "experiments", type_="foreignkey")
    op.drop_constraint("experiments_owner_membership_id_fkey", "experiments", type_="foreignkey")
    for name in (
        "chk_experiments_predecessor_not_self",
        "chk_experiments_context_revision_nonnegative",
        "chk_experiments_record_revision_nonnegative",
        "chk_experiments_experiment_type",
        "chk_experiments_legacy_status",
        "chk_experiments_status",
    ):
        op.drop_constraint(name, "experiments", type_="check")
    op.execute(
        "UPDATE experiments SET status = legacy_status, legacy_status = NULL"
        " WHERE legacy_status IS NOT NULL"
    )
    for column in (
        "context_revision",
        "record_revision",
        "predecessor_id",
        "owner_membership_id",
        "program",
        "experiment_type",
        "legacy_status",
    ):
        op.drop_column("experiments", column)
    op.drop_constraint(
        "uq_workspace_memberships_id_workspace", "workspace_memberships", type_="unique"
    )
