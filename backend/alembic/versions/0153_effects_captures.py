"""Retain exact Effects evidence at completion and before analysis plan revisions.

Alpha needs no corpus reload. Downgrade refuses to discard captured evidence.
"""

import sqlalchemy as sa

from alembic import op

revision = "effects_captures_20261206"
down_revision = "catalogue_scopes_20261206"
branch_labels = None
depends_on = None

_CAPTURE = "experiment_effects_captures"
_COMPLETION = "experiment_completion_effects_pins"
_REVISION = "experiment_analysis_plan_effects_pins"
_SNAPSHOTS = "experiment_completion_snapshots"
_PLANS = "experiment_analysis_plan_revisions"
_SCOPE = ("experiment_id", "workspace_id")


def _columns(table, *names):
    return [f"{table}.{name}" for name in names]


def _scalar_manifest_versions(*, upgrade: bool) -> None:
    definitions = (
        ("fermplot_guard_completion_publication", "= '2'", "IN ('2', '3')"),
        (
            "fermplot_check_completion_scalar_pins",
            "IS DISTINCT FROM '2'",
            "IS DISTINCT FROM '2' AND snapshot.response_manifest->>'schema_version' IS DISTINCT FROM '3'",
        ),
    )
    for name, v2, v3 in definitions:
        definition = op.get_bind().scalar(
            sa.text(f"SELECT pg_get_functiondef('public.{name}()'::regprocedure)")
        )
        before, after = (v2, v3) if upgrade else (v3, v2)
        assert definition.count(before) == 1
        op.execute(definition.replace(before, after))


def upgrade() -> None:
    """Add scoped, retained fits and seal the pins of each publication."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        _CAPTURE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("response_id", sa.Uuid(), nullable=False),
        sa.Column("plan_revision_id", sa.Uuid(), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("payload_digest", sa.Text(), nullable=False),
        sa.Column("inputs_digest", sa.Text()),
        sa.Column("model_version", sa.Integer(), nullable=False),
        sa.Column("cause", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            _SCOPE,
            _columns("experiments", "id", "workspace_id"),
            name="fk_effects_capture_experiment",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ("response_id", *_SCOPE),
            _columns("experiment_response_definitions", "id", *_SCOPE),
            name="fk_effects_capture_response",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ("plan_revision_id", *_SCOPE),
            _columns(_PLANS, "id", *_SCOPE),
            name="fk_effects_capture_revision",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("response_id", "payload_digest", name="uq_effects_capture_payload"),
        sa.UniqueConstraint("id", "response_id", *_SCOPE, name="uq_effects_capture_scope"),
        sa.CheckConstraint(
            "cause IN ('completion', 'plan_revision')", name="chk_effects_capture_cause"
        ),
    )
    for table, parent, prefix, key in (
        (_COMPLETION, _SNAPSHOTS, "completion", "snapshot_id"),
        (_REVISION, _PLANS, "analysis_plan", "plan_revision_id"),
    ):
        op.create_table(
            table,
            sa.Column(key, sa.Uuid(), primary_key=True),
            sa.Column("response_id", sa.Uuid(), primary_key=True),
            sa.Column("experiment_id", sa.Uuid(), nullable=False),
            sa.Column("workspace_id", sa.Uuid(), nullable=False),
            sa.Column("capture_id", sa.Uuid(), nullable=False),
            sa.ForeignKeyConstraint(
                (key, *_SCOPE),
                _columns(parent, "id", *_SCOPE),
                name=f"fk_{prefix}_effects_{key.removesuffix('_id').removeprefix('plan_')}",
                ondelete="CASCADE",
                **({"deferrable": True, "initially": "DEFERRED"} if table == _REVISION else {}),
            ),
            sa.ForeignKeyConstraint(
                ("capture_id", "response_id", *_SCOPE),
                _columns(_CAPTURE, "id", "response_id", *_SCOPE),
                name=f"fk_{prefix}_effects_capture",
                ondelete="CASCADE",
            ),
        )
    for table in (_CAPTURE, _COMPLETION, _REVISION):
        op.execute(f"""
            CREATE TRIGGER trg_effects_immutable BEFORE UPDATE ON {table}
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
            CREATE TRIGGER trg_effects_retained BEFORE DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
        """)
    _scalar_manifest_versions(upgrade=True)
    op.execute(f"""
        CREATE TRIGGER trg_plan_effects_sealed BEFORE INSERT ON {_REVISION}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_late_plan_coding();
        CREATE TRIGGER trg_completion_effects_publication BEFORE INSERT ON {_COMPLETION}
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_completion_publication();

        CREATE FUNCTION public.fermplot_check_completion_effects_pins() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT item->>'response_id', item->>'capture_id'
                FROM jsonb_array_elements(NEW.response_manifest->'effects') AS item
                WHERE item->>'capture_id' IS NOT NULL
                EXCEPT
                SELECT response_id::text, capture_id::text FROM public.{_COMPLETION}
                WHERE snapshot_id = NEW.id
            ) OR (
                SELECT count(*) FROM public.{_COMPLETION} WHERE snapshot_id = NEW.id
            ) <> (
                SELECT count(*) FROM jsonb_array_elements(NEW.response_manifest->'effects') AS item
                WHERE item->>'capture_id' IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'completion Effects pins do not match the manifest' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_completion_snapshot_effects_pins
        AFTER INSERT ON {_SNAPSHOTS} DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_completion_effects_pins();
    """)


def downgrade() -> None:
    """Remove empty capture storage and restore the v2 publication checks."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_SNAPSHOTS}, {_CAPTURE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text(f"""
        SELECT EXISTS (SELECT 1 FROM {_CAPTURE}) OR EXISTS (
            SELECT 1 FROM {_SNAPSHOTS} WHERE response_manifest->>'schema_version' = '3'
        )
    """)
    ):
        raise RuntimeError("Retained Effects evidence requires a backup to downgrade")
    op.execute(f"DROP TRIGGER trg_completion_snapshot_effects_pins ON {_SNAPSHOTS}")
    op.execute("DROP FUNCTION public.fermplot_check_completion_effects_pins()")
    for table in (_REVISION, _COMPLETION, _CAPTURE):
        op.drop_table(table)
    _scalar_manifest_versions(upgrade=False)
