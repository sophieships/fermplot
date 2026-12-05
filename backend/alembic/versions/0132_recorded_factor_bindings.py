"""Tie recorded factor values to the binding in force at their authored revision.

Preserve assignments without a uniquely evidenced interval in experiment-owned
quarantine. Keep existing frozen payloads and supersession evidence. Alpha needs
no corpus reload. Downgrade requires a backup once there is recorded evidence.

Revision ID: factor_bindings_20261205_01
Revises: product_aliases_20261205_01
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "factor_bindings_20261205_01"
down_revision = "product_aliases_20261205_01"
branch_labels = None
depends_on = None

_ASSIGNMENTS = "condition_assignments"
_BINDINGS = "experiment_unit_bindings"
_QUARANTINE = "condition_assignments_quarantine"
_BINDING_SCOPE = ["unit_id", "experiment_id", "workspace_id"]


def _assignment_lineage(*, with_binding: bool) -> None:
    binding = "'binding_id', " if with_binding else ""
    op.execute(f"""
        DROP TRIGGER trg_condition_assignments_immutable_lineage ON condition_assignments;
        CREATE TRIGGER trg_condition_assignments_immutable_lineage
        BEFORE UPDATE ON condition_assignments
        FOR EACH ROW EXECUTE FUNCTION fermplot_keep_lineage_identity(
            'id', 'created_at', 'workspace_id', 'experiment_id', 'unit_id', {binding}
            'factor_id', 'factor_version_id', 'kind', 'value_numeric', 'value_categorical',
            'provenance', 'reason', 'actor_name', 'actor_principal_id', 'change_id',
            '+superseded_at', '+superseded_by_change_id');
    """)


def upgrade() -> None:
    """Separate planned and recorded lineage and retain unresolved legacy assignments."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_ASSIGNMENTS, sa.Column("binding_id", sa.Uuid(), nullable=True))
    op.create_table(
        _QUARANTINE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("assignment", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="condition_quarantine_experiment_fkey",
            ondelete="CASCADE",
        ),
    )
    op.create_index("idx_condition_quarantine_experiment", _QUARANTINE, ["experiment_id"])
    op.execute("""
        WITH candidates AS (
            SELECT assignment.id, (array_agg(binding.id))[1] AS binding_id
            FROM condition_assignments AS assignment
            JOIN experiment_changes AS authored ON authored.id = assignment.change_id
            JOIN experiment_unit_bindings AS binding
              ON (binding.unit_id, binding.experiment_id, binding.workspace_id)
               = (assignment.unit_id, assignment.experiment_id, assignment.workspace_id)
            LEFT JOIN experiment_changes AS opened ON opened.id = binding.bound_change_id
            LEFT JOIN experiment_changes AS closed ON closed.id = binding.unbound_change_id
            WHERE assignment.kind = 'recorded'
              AND authored.operation = 'experiment.conditions.edit'
              AND (binding.bound_change_id IS NULL OR opened.record_revision < authored.record_revision)
              AND (binding.unbound_at IS NULL OR authored.record_revision < closed.record_revision)
            GROUP BY assignment.id
            HAVING count(*) = 1
        )
        UPDATE condition_assignments AS assignment SET binding_id = candidates.binding_id
        FROM candidates WHERE assignment.id = candidates.id;

        ALTER TABLE condition_assignments DISABLE TRIGGER trg_condition_assignments_retained;
        WITH unresolved AS (
            DELETE FROM condition_assignments WHERE kind = 'recorded' AND binding_id IS NULL
            RETURNING *
        )
        INSERT INTO condition_assignments_quarantine (id, experiment_id, workspace_id, assignment)
        SELECT id, experiment_id, workspace_id, to_jsonb(unresolved) - 'binding_id' FROM unresolved;
        ALTER TABLE condition_assignments ENABLE TRIGGER trg_condition_assignments_retained;

        CREATE TRIGGER trg_condition_quarantine_immutable
        BEFORE UPDATE ON condition_assignments_quarantine
        FOR EACH ROW EXECUTE FUNCTION fermplot_refuse_update();
        CREATE TRIGGER trg_condition_quarantine_retained
        BEFORE DELETE ON condition_assignments_quarantine
        FOR EACH ROW EXECUTE FUNCTION fermplot_retain_experiment_history();
    """)
    _assignment_lineage(with_binding=True)
    op.create_unique_constraint("uq_binding_id_unit_scope", _BINDINGS, ["id", *_BINDING_SCOPE])
    op.create_foreign_key(
        "condition_assignments_binding_fkey",
        _ASSIGNMENTS,
        _BINDINGS,
        ["binding_id", *_BINDING_SCOPE],
        ["id", *_BINDING_SCOPE],
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_check_constraint(
        "chk_condition_binding_kind", _ASSIGNMENTS, "(kind = 'recorded') = (binding_id IS NOT NULL)"
    )
    op.drop_index("uq_condition_assignments_current", table_name=_ASSIGNMENTS)
    op.create_index(
        "idx_condition_assignments_current_unit", _ASSIGNMENTS, ["unit_id"],
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.create_index("idx_condition_assignments_binding_id", _ASSIGNMENTS, ["binding_id"])
    for kind, identity in (("planned", "unit_id"), ("recorded", "binding_id")):
        op.create_index(
            f"uq_condition_assignments_{kind}_current",
            _ASSIGNMENTS,
            [identity, "factor_id"],
            unique=True,
            postgresql_where=sa.text(f"kind = '{kind}' AND superseded_at IS NULL"),
        )


def downgrade() -> None:
    """Restore unit-only assignments when no recorded evidence would lose lineage."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        LOCK TABLE condition_assignments IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM condition_assignments WHERE kind = 'recorded') OR
               EXISTS (SELECT 1 FROM condition_assignments_quarantine) THEN
                RAISE EXCEPTION 'Downgrade would discard recorded factor evidence; restore a backup';
            END IF;
        END $$;
    """)
    op.create_index(
        "uq_condition_assignments_current", _ASSIGNMENTS, ["unit_id", "factor_id", "kind"],
        unique=True, postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.drop_index("uq_condition_assignments_recorded_current", table_name=_ASSIGNMENTS)
    op.drop_index("uq_condition_assignments_planned_current", table_name=_ASSIGNMENTS)
    op.drop_index("idx_condition_assignments_current_unit", table_name=_ASSIGNMENTS)
    op.drop_index("idx_condition_assignments_binding_id", table_name=_ASSIGNMENTS)
    op.drop_constraint("chk_condition_binding_kind", _ASSIGNMENTS, type_="check")
    op.drop_constraint("condition_assignments_binding_fkey", _ASSIGNMENTS, type_="foreignkey")
    op.drop_constraint("uq_binding_id_unit_scope", _BINDINGS, type_="unique")
    _assignment_lineage(with_binding=False)
    op.drop_column(_ASSIGNMENTS, "binding_id")
    op.drop_table(_QUARANTINE)
