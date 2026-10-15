"""Make a parser family's decoding options part of a source's interpretation identity.

``interpretation_options`` holds the canonical JSON text of the options a parser family
decodes with, such as the AMBR station adapter's channels, interval and member manifest
digest. The generated fingerprint appends it only when it is present, so every existing
row, whose options are NULL, keeps the fingerprint bytes it already stores. PostgreSQL 16
cannot change a generated expression in place, so the column and its unique index are
rebuilt; ``data_sources`` holds one row per uploaded file.

Revision ID: interp_options_20261015_01
Revises: value_condition_20261015_01
Create Date: 2026-10-15
"""

import sqlalchemy as sa
from alembic import op

revision = "interp_options_20261015_01"
down_revision = "value_condition_20261015_01"
branch_labels = None
depends_on = None

_INDEX = "ix_data_sources_run_checksum_interpretation"
_CHECK = "chk_data_sources_interpretation_options"
_FUNCTION = "fermplot_data_source_interpretation_immutable"
_BASE_SQL = (
    "source_kind || chr(31) || "
    "COALESCE(interpretation_timezone, '') || chr(31) || "
    "timestamp_policy || chr(31) || parser_version"
)
_PREVIOUS_FINGERPRINT = f"encode(digest({_BASE_SQL}, 'sha256'), 'hex')"
_FINGERPRINT = (
    f"encode(digest({_BASE_SQL} || COALESCE(chr(31) || interpretation_options, ''), "
    "'sha256'), 'hex')"
)


def _replace_fingerprint(expression: str) -> None:
    op.drop_index(_INDEX, table_name="data_sources")
    op.drop_column("data_sources", "interpretation_fingerprint")
    op.add_column(
        "data_sources",
        sa.Column(
            "interpretation_fingerprint",
            sa.String(length=64),
            sa.Computed(expression, persisted=True),
            nullable=False,
        ),
    )
    op.create_index(
        _INDEX,
        "data_sources",
        ["run_id", "checksum", "interpretation_fingerprint"],
        unique=True,
        postgresql_where=sa.text("checksum IS NOT NULL"),
    )


def _immutability_function(columns: tuple[str, ...]) -> str:
    new = ",\n                ".join(f"NEW.{column}" for column in columns)
    old = ",\n                ".join(f"OLD.{column}" for column in columns)
    return f"""
        CREATE OR REPLACE FUNCTION public.{_FUNCTION}()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $function$
        BEGIN
            IF NEW.source_kind IS NULL
               OR NEW.source_kind NOT IN ('timeseries', 'assay') THEN
                RETURN NEW;
            END IF;
            IF ({new})
               IS DISTINCT FROM
               ({old}) THEN
                RAISE EXCEPTION USING
                    ERRCODE = '23514',
                    CONSTRAINT = 'data_source_interpretation_immutable',
                    MESSAGE = 'data source interpretation is immutable';
            END IF;
            RETURN NEW;
        END;
        $function$;
    """


_PREVIOUS_COLUMNS = (
    "source_kind", "interpretation_timezone", "timestamp_policy", "parser_version",
)


def upgrade() -> None:
    """Add the options column, fold it into the fingerprint and freeze it."""
    op.add_column("data_sources", sa.Column("interpretation_options", sa.Text(), nullable=True))
    op.create_check_constraint(
        _CHECK,
        "data_sources",
        "interpretation_options IS NULL "
        "OR jsonb_typeof(interpretation_options::jsonb) = 'object'",
    )
    _replace_fingerprint(_FINGERPRINT)
    op.execute(_immutability_function((*_PREVIOUS_COLUMNS, "interpretation_options")))


def downgrade() -> None:
    """Restore the four-field identity, refusing while any source depends on options."""
    dependent = op.get_bind().execute(
        sa.text("SELECT count(*) FROM data_sources WHERE interpretation_options IS NOT NULL")
    ).scalar_one()
    if dependent:
        raise RuntimeError(
            f"{dependent} data sources are identified by interpretation options; "
            "restore a backup taken before revision interp_options_20261015_01 instead"
        )
    op.execute(_immutability_function(_PREVIOUS_COLUMNS))
    _replace_fingerprint(_PREVIOUS_FINGERPRINT)
    op.drop_constraint(_CHECK, "data_sources", type_="check")
    op.drop_column("data_sources", "interpretation_options")
