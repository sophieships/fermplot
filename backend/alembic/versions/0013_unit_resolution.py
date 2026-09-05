"""Persist unit-resolution states, controlled aliases, and canonical assay values.

Revision ID: unit_resolution_20260904_01
Revises: dup_ts_index_20260904_01
Create Date: 2026-09-04

This revision adds the columns the unit resolution service persists
(docs/contracts/metric-identity.md, "Unit resolution delivery amendment (2026-09-04)"):
the ``unit_aliases`` table and its six seeded spellings, ``unit_resolution`` and
``unit_symbol_raw`` on ``metric_mappings``, ``unit_resolution`` on
``measurements_normalized``, and ``canonical_value_numeric`` / ``canonical_unit_id`` on
``assay_results``.

Nothing is deleted or overwritten. The state backfill reconstructs only what the old
rows can support, and the two tables support different amounts:

- ``measurements_normalized`` carries ``original_unit_id``, so a source unit means
  ``resolved``, a normalized unit alone means ``absent_default``, and neither means
  ``absent``.
- ``metric_mappings`` carries no source symbol, but ``column_name`` still holds the
  header, and a header states its unit in a trailing parenthetical. A mapping with a
  unit and no parenthetical therefore adopted the metric default (``absent_default``).
  A mapping with a unit and a parenthetical is ``resolved``, and that is the one
  reconstruction that can be wrong: the pre-revision pipeline wrote the metric default
  into ``unit_id`` when the header symbol did not resolve, and nothing distinguishes
  that row from a real match. Those mappings are repaired the next time their data
  source is reprocessed, by ``IngestionPipeline._repair_legacy_mapping_unit``, which
  re-resolves the header for any confirmed mapping that has no ``unit_symbol_raw``.

The assay backfill is exact. Rows already reported in the analyte's canonical unit are
copied set-based, so the canonical value is bit-identical to the reported one. The
remaining convertible rows are converted with the same rational arithmetic the
conversion service uses, rather than in SQL ``numeric``, which cannot take a binary64
without going through its decimal text. Rows whose unit shares no base-unit root with
the analyte's canonical unit, rows of an analyte with no default unit, and rows holding
a non-finite value keep NULL canonical fields: no conversion is defined for them. The
counts are logged.
"""

import logging
import math
from fractions import Fraction

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "unit_resolution_20260904_01"
down_revision = "dup_ts_index_20260904_01"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_STATES = ("absent", "absent_default", "resolved", "explicit_unresolved")
_ALIAS_SEED = (
    ("°C", "C"),
    ("degC", "C"),
    ("deg C", "C"),
    ("μm", "um"),
    ("mmol/L/hr", "mmol/L*hr"),
    ("g/L/hr", "g/L/h"),
)
_CONVERSION_BATCH = 500


# A column header carries its unit in a trailing parenthetical, so a mapping whose
# `column_name` has none and yet holds a unit adopted the metric default. A mapping whose
# header did supply a symbol cannot be told apart here: the pre-revision pipeline recorded
# neither the symbol nor the outcome, so it is `resolved` until a reprocess re-resolves it
# (`IngestionPipeline._repair_legacy_mapping_unit`).
_MAPPING_STATE_CASE = """CASE
    WHEN unit_id IS NULL THEN 'absent'
    WHEN column_name ~ '\\(.+\\)' THEN 'resolved'
    ELSE 'absent_default'
END"""

_NORMALIZED_STATE_CASE = """CASE
    WHEN original_unit_id IS NOT NULL THEN 'resolved'
    WHEN unit_id IS NOT NULL THEN 'absent_default'
    ELSE 'absent'
END"""


def _state_check(column: str) -> str:
    allowed = ",".join(f"'{state}'" for state in _STATES)
    return f"{column} IN ({allowed})"


def _seed_aliases() -> None:
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO unit_aliases (unit_id, alias)
            SELECT u.id, seed.alias
            FROM (VALUES {values}) AS seed(alias, symbol)
            JOIN units u ON u.symbol = seed.symbol
            ON CONFLICT (alias) DO NOTHING
            """.format(
                values=",".join(
                    f"(:alias_{index}, :symbol_{index})"
                    for index in range(len(_ALIAS_SEED))
                )
            )
        ),
        {
            key: value
            for index, (alias, symbol) in enumerate(_ALIAS_SEED)
            for key, value in (
                (f"alias_{index}", alias),
                (f"symbol_{index}", symbol),
            )
        },
    )


def _add_state_column(table: str, *, case_expression: str) -> None:
    op.add_column(
        table,
        sa.Column("unit_resolution", sa.String(length=20), nullable=True),
    )
    op.execute(f"UPDATE {table} SET unit_resolution = {case_expression}")
    op.alter_column(
        table,
        "unit_resolution",
        nullable=False,
        server_default="absent",
    )
    op.create_check_constraint(
        f"chk_{table}_unit_resolution",
        table,
        _state_check("unit_resolution"),
    )


def _unit_chains() -> tuple[dict[str, list[tuple[Fraction, Fraction]]], dict[str, str]]:
    """Return each unit's ratio steps toward its base-unit root, and that root's id.

    A unit whose chain contains a step with no usable factor is in neither map: no
    conversion is defined through it.
    """
    rows = (
        op.get_bind()
        .execute(
            sa.text(
                """
                SELECT id::text, base_unit_id::text,
                       conversion_factor_numerator, conversion_factor_denominator,
                       conversion_offset_numerator, conversion_offset_denominator
                FROM units
                """
            )
        )
        .all()
    )
    by_id = {row[0]: row for row in rows}
    steps_by_id: dict[str, list[tuple[Fraction, Fraction]]] = {}
    root_by_id: dict[str, str] = {}
    for unit_id in by_id:
        steps: list[tuple[Fraction, Fraction]] = []
        current = unit_id
        seen: set[str] = set()
        usable = True
        while True:
            if current in seen:
                raise RuntimeError(f"Unit {unit_id} has a cyclic base-unit chain")
            seen.add(current)
            _, base_id, factor_num, factor_den, offset_num, offset_den = by_id[current]
            if base_id is None:
                break
            if factor_num is None or factor_den is None or factor_num == 0:
                usable = False
                break
            offset = (
                Fraction(offset_num, offset_den)
                if offset_num is not None and offset_den is not None
                else Fraction(0)
            )
            steps.append((Fraction(factor_num, factor_den), offset))
            current = base_id
        if usable:
            steps_by_id[unit_id] = steps
            root_by_id[unit_id] = current
    return steps_by_id, root_by_id


def _convert(
    value: float,
    source: str,
    target: str,
    steps_by_id: dict[str, list[tuple[Fraction, Fraction]]],
) -> float:
    """Convert one value between two units of the same root in exact rational arithmetic."""
    root = Fraction(value)
    for factor, offset in steps_by_id[source]:
        root = root * factor + offset
    for factor, offset in reversed(steps_by_id[target]):
        root = (root - offset) / factor
    return float(root)


def _backfill_assay_canonicals() -> None:
    bind = op.get_bind()
    identical = bind.execute(
        sa.text(
            """
            UPDATE assay_results ar
            SET canonical_value_numeric = ar.value_numeric,
                canonical_unit_id = ar.unit_id
            FROM measurement_types mt
            WHERE ar.measurement_type_id = mt.id
              AND ar.unit_id IS NOT NULL
              AND ar.unit_id = mt.default_unit_id
              AND ar.value_numeric IS NOT NULL
            """
        )
    )
    steps_by_id, root_by_id = _unit_chains()
    pending = bind.execute(
        sa.text(
            """
            SELECT ar.id::text, ar.value_numeric, ar.unit_id::text, mt.default_unit_id::text
            FROM assay_results ar
            JOIN measurement_types mt ON mt.id = ar.measurement_type_id
            WHERE ar.canonical_value_numeric IS NULL
              AND ar.value_numeric IS NOT NULL
              AND ar.unit_id IS NOT NULL
              AND mt.default_unit_id IS NOT NULL
            """
        )
    ).all()

    converted = []
    skipped_dimension = 0
    skipped_non_finite = 0
    for result_id, value, unit_id, canonical_id in pending:
        root = root_by_id.get(unit_id)
        if root is None or root != root_by_id.get(canonical_id):
            skipped_dimension += 1
            continue
        # float8 admits NaN and the pre-#649 API accepted one; no rational can hold it.
        if not math.isfinite(float(value)):
            skipped_non_finite += 1
            continue
        converted.append(
            {
                "result_id": result_id,
                "value": _convert(float(value), unit_id, canonical_id, steps_by_id),
                "canonical_unit_id": canonical_id,
            }
        )

    statement = sa.text(
        """
        UPDATE assay_results
        SET canonical_value_numeric = :value,
            canonical_unit_id = CAST(:canonical_unit_id AS uuid)
        WHERE id = CAST(:result_id AS uuid)
        """
    )
    for start in range(0, len(converted), _CONVERSION_BATCH):
        bind.execute(statement, converted[start : start + _CONVERSION_BATCH])

    logger.warning(
        "Assay canonical backfill: %s already canonical, %s converted, %s left NULL "
        "(%s of another dimension, %s non-finite)",
        identical.rowcount,
        len(converted),
        skipped_dimension + skipped_non_finite,
        skipped_dimension,
        skipped_non_finite,
    )


def upgrade() -> None:
    op.create_table(
        "unit_aliases",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column(
            "unit_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("units.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("alias", sa.String(length=50), nullable=False, unique=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    _seed_aliases()

    op.add_column(
        "metric_mappings",
        sa.Column("unit_symbol_raw", sa.String(length=50), nullable=True),
    )
    _add_state_column("metric_mappings", case_expression=_MAPPING_STATE_CASE)
    _add_state_column("measurements_normalized", case_expression=_NORMALIZED_STATE_CASE)

    op.add_column(
        "assay_results",
        sa.Column("canonical_value_numeric", sa.Float(), nullable=True),
    )
    op.add_column(
        "assay_results",
        sa.Column(
            "canonical_unit_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "fk_assay_results_canonical_unit_id_units",
        "assay_results",
        "units",
        ["canonical_unit_id"],
        ["id"],
    )
    _backfill_assay_canonicals()
    op.create_check_constraint(
        "chk_assay_results_canonical_pair",
        "assay_results",
        "(canonical_value_numeric IS NULL) = (canonical_unit_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("chk_assay_results_canonical_pair", "assay_results", type_="check")
    op.drop_constraint("fk_assay_results_canonical_unit_id_units", "assay_results")
    op.drop_column("assay_results", "canonical_unit_id")
    op.drop_column("assay_results", "canonical_value_numeric")
    op.drop_constraint(
        "chk_measurements_normalized_unit_resolution",
        "measurements_normalized",
        type_="check",
    )
    op.drop_column("measurements_normalized", "unit_resolution")
    op.drop_constraint("chk_metric_mappings_unit_resolution", "metric_mappings", type_="check")
    op.drop_column("metric_mappings", "unit_resolution")
    op.drop_column("metric_mappings", "unit_symbol_raw")
    op.drop_table("unit_aliases")
