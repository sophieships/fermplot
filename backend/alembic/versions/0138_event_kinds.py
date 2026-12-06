"""Classify existing events and preserve recorded operation modes.

Alpha can upgrade in place without reloading the corpus. Downgrade preserves source
labels and refuses to discard event or operation mode declarations.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "event_kinds_20261206_01"
down_revision = "system_identity_20261205_01"
branch_labels = None
depends_on = None

_EVENT_KINDS = (
    ("inoculation", "Inoculation", ["inoculation"]),
    ("transfer", "Transfer", []),
    ("feed_start", "Batch end or feed start", ["feed_start"]),
    ("induction", "Induction or production start", ["induction", "production_start"]),
    ("temperature_shift", "Temperature shift", ["temperature_shift"]),
    ("antifoam_addition", "Antifoam addition", []),
    ("foam_out", "Foam-out", []),
    ("contamination_detected", "Contamination detected", []),
    ("utility_upset", "Utility upset", []),
    ("probe_calibration", "Probe calibration", []),
    ("partial_harvest", "Partial harvest", []),
    ("final_harvest", "Final harvest", ["harvest"]),
    ("unassigned", "Unassigned", []),
)

_OPERATION_MODES = (
    ("batch", "Batch", ["batch"]),
    ("fed_batch", "Fed-batch", ["fed_batch"]),
    ("repeated_batch", "Repeated or semi-continuous", []),
    ("continuous", "Continuous", ["continuous"]),
    ("perfusion", "Perfusion", ["perfusion"]),
)


_EVENT_CHECKS = {
    "kind_origin_shape": "(jsonb_typeof(kind_origin) = 'object' "
    "AND kind_origin->>'kind' IN ('default_rule', 'person')) IS TRUE",
    "trigger_shape": "trigger IS NULL OR (jsonb_typeof(trigger) = 'object' "
    "AND trigger->>'kind' IN ('time', 'criterion')) IS TRUE",
    "trigger_kind": "trigger IS NULL OR event_kind IN ('transfer', 'induction')",
}


def _seed(name, rows):
    table = op.create_table(
        name,
        sa.Column("code", sa.Text(), primary_key=True),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("aliases", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("retired_at", postgresql.TIMESTAMP(timezone=True)),
    )
    op.bulk_insert(
        table,
        [
            dict(code=code, label=label, position=position, aliases=aliases)
            for position, (code, label, aliases) in enumerate(rows, 1)
        ],
    )


def _alias_matches(connection, query, catalog):
    labels = connection.scalars(sa.text(query)).all()
    aliases = {alias: code for code, _, names in catalog for alias in names}
    return {"labels": labels, "codes": [aliases.get(label.casefold().strip()) for label in labels]}


def upgrade() -> None:
    """Seed the catalogs and preserve existing event and operation mode evidence."""
    _seed("event_kinds", _EVENT_KINDS)
    _seed("operation_modes", _OPERATION_MODES)
    op.add_column("run_events", sa.Column("event_kind", sa.Text(), sa.ForeignKey("event_kinds.code")))
    op.add_column("run_events", sa.Column("kind_origin", postgresql.JSONB()))
    op.add_column("run_events", sa.Column("trigger", postgresql.JSONB()))
    op.add_column("runs", sa.Column("operation_mode", sa.Text(), sa.ForeignKey("operation_modes.code")))
    op.add_column("runs", sa.Column("operation_mode_origin", postgresql.JSONB()))

    connection = op.get_bind()
    connection.execute(
        sa.text("""
            UPDATE run_events AS event
            SET event_kind = COALESCE(classification.code, 'unassigned'),
                kind_origin = jsonb_build_object(
                    'kind', 'default_rule', 'rule_id', 'event_kind_from_label',
                    'version', 1, 'source_label', event.event_type
                )
            FROM unnest(CAST(:labels AS text[]), CAST(:codes AS text[]))
                AS classification(label, code)
            WHERE event.event_type = classification.label
        """),
        _alias_matches(connection, "SELECT DISTINCT event_type FROM run_events", _EVENT_KINDS),
    )
    connection.execute(
        sa.text("""
            UPDATE runs AS run
            SET operation_mode = mode.code,
                operation_mode_origin = jsonb_build_object(
                    'kind', 'source', 'source', 'corpus_manifest', 'source_label', mode.label
                )
            FROM unnest(CAST(:labels AS text[]), CAST(:codes AS text[])) AS mode(label, code)
            WHERE mode.code IS NOT NULL AND run.metadata->>'operation_mode' = mode.label
        """),
        _alias_matches(
            connection,
            "SELECT DISTINCT metadata->>'operation_mode' FROM runs "
            "WHERE jsonb_typeof(metadata->'operation_mode') = 'string'",
            _OPERATION_MODES,
        ),
    )
    op.alter_column("run_events", "event_kind", nullable=False)
    op.alter_column("run_events", "kind_origin", nullable=False)
    for name, expression in _EVENT_CHECKS.items():
        op.create_check_constraint(f"ck_run_events_{name}", "run_events", expression)


def downgrade() -> None:
    """Drop derived classifications if no declarations would be lost."""
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM runs WHERE operation_mode_origin IS NOT NULL
                AND (operation_mode_origin->>'kind' = 'source'
                     AND operation_mode_origin->>'source' = 'corpus_manifest'
                     AND operation_mode_origin->>'source_label' = metadata->>'operation_mode')
                    IS NOT TRUE
            ) OR EXISTS (SELECT 1 FROM run_events
                           WHERE trigger IS NOT NULL OR kind_origin->>'kind' = 'person') THEN
                RAISE EXCEPTION 'Run fact declarations require a backup before downgrade';
            END IF;
        END $$;
    """)
    op.drop_column("runs", "operation_mode_origin")
    op.drop_column("runs", "operation_mode")
    for name in _EVENT_CHECKS:
        op.drop_constraint(f"ck_run_events_{name}", "run_events", type_="check")
    op.drop_column("run_events", "trigger")
    op.drop_column("run_events", "kind_origin")
    op.drop_column("run_events", "event_kind")
    op.drop_table("operation_modes")
    op.drop_table("event_kinds")
