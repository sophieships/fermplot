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

No value is overwritten. A mapping's state is reconstructed from the header text
``column_name`` still holds: the first parenthetical, the one
``CSVProcessor._extract_unit`` takes, is written to ``unit_symbol_raw`` and resolved
against ``units.symbol`` and the aliases seeded above, under the resolution service's key
rule (surrounding whitespace trimmed, the micro sign folded onto Greek mu, case never
folded). A confirmed mapping that carries a unit keeps it and is ``resolved``: an
operator's choice is a resolution, and ``unit_symbol_raw`` still records the header text.
Otherwise a symbol that resolves is ``resolved`` and keeps the unit the mapping already
carries, or adopts the header's unit when it carries none; a symbol that resolves to
nothing is ``explicit_unresolved`` and drops the unit, which is the #634 substitution; a
header with no parenthetical is ``absent_default`` when the mapping carries a unit and
``absent`` when it does not. Resolving here rather than at the next reprocess is what
makes ``unit_symbol_raw`` mean the same thing on every row, old and new: the header's
unit text as supplied, clamped to the column's 50 characters, NULL when the header
supplied none.

Every normalized row takes the state of the mapping that produced it, because the row's
own columns cannot tell a converted row from a substituted one. Its value, ``unit_id``
and curated measurement are left exactly as they are, including for a row this revision
labels ``explicit_unresolved``: a revision does not delete or restate curated scientific
data (``docs/pre-v0-1-migration-policy.md``). Reprocessing the data source is the repair
— normalization runs again from the reconstructed mapping, and the substituted unit goes.

The assay backfill is exact. Rows already reported in the analyte's canonical unit are
copied set-based, so the canonical value is bit-identical to the reported one. The
remaining convertible rows are converted with the same rational arithmetic the
conversion service uses, rather than in SQL ``numeric``, which cannot take a binary64
without going through its decimal text. Rows whose unit shares no base-unit root with
the analyte's canonical unit, rows of an analyte with no default unit, and rows holding
a non-finite value keep NULL canonical fields on both branches: no canonical value is
defined for them. The counts are logged.
"""

import logging
import math
from collections.abc import Callable
from fractions import Fraction

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "unit_resolution_20260904_01"
down_revision = "dup_ts_index_20260904_01"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_MAPPING_STATES = ("absent", "absent_default", "resolved", "explicit_unresolved")
# `incompatible` is a normalized row's record of a conversion that was refused; a mapping
# never holds it (docs/contracts/metric-identity.md, "Where the state is persisted").
_NORMALIZED_STATES = (*_MAPPING_STATES, "incompatible")
_ALIAS_SEED = (
    ("°C", "C"),
    ("degC", "C"),
    ("deg C", "C"),
    ("μm", "um"),
    ("mmol/L/hr", "mmol/L*hr"),
    ("g/L/hr", "g/L/h"),
)
_CONVERSION_BATCH = 500

# float8 admits NaN and the infinities and the pre-#649 API accepted them; no canonical
# value can hold one, so both branches of the assay backfill leave them NULL. `NOT IN`,
# not `<>`: PostgreSQL holds `NaN = NaN` true, so `value <> value` never excludes a NaN.
_FINITE_VALUE = (
    "ar.value_numeric NOT IN "
    "('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)"
)


_NORMALIZED_STATE_CASE = """CASE
    WHEN original_unit_id IS NOT NULL THEN 'resolved'
    WHEN unit_id IS NOT NULL THEN 'absent_default'
    ELSE 'absent'
END"""

# The resolution service's lookup key, in SQL: surrounding whitespace trimmed and the
# micro sign folded onto Greek mu. Case is never folded, so `mg/l` stays unresolved here
# exactly as it does in `app.services.unit_resolution.symbol_lookup_key`.
_LOOKUP_KEY = "translate(btrim({expr}, E' \\t\\n\\r'), '\u00b5', '\u03bc')"

# The header's first parenthetical, which is the one `CSVProcessor._extract_unit` takes,
# matched against the catalog and the aliases under the resolution key rule.
_HEADER_MATCH = """
header AS (
    SELECT id,
           substring(column_name from '\\(([^)]+)\\)') AS symbol_raw
    FROM metric_mappings
),
matched AS (
    SELECT h.id,
           h.symbol_raw,
           (
               SELECT candidate.unit_id
               FROM (
                   SELECT id AS unit_id, symbol AS text, 0 AS precedence FROM units
                   UNION ALL
                   SELECT unit_id, alias AS text, 1 AS precedence FROM unit_aliases
               ) candidate
               WHERE {candidate_key} = {header_key}
               ORDER BY candidate.precedence, candidate.text
               LIMIT 1
           ) AS unit_id
    FROM header h
)
""".format(
    candidate_key=_LOOKUP_KEY.format(expr="candidate.text"),
    header_key=_LOOKUP_KEY.format(expr="h.symbol_raw"),
)

_MAPPING_BACKFILL = f"""
WITH {_HEADER_MATCH}
UPDATE metric_mappings m
-- `left`: a parenthetical over 50 characters is longer than `unit_aliases.alias` (50),
-- so it equals no symbol or alias and cannot resolve.
SET unit_symbol_raw = left(matched.symbol_raw, 50),
    unit_id = CASE
        WHEN m.is_confirmed AND m.unit_id IS NOT NULL THEN m.unit_id
        WHEN matched.symbol_raw IS NULL THEN m.unit_id
        WHEN matched.unit_id IS NULL THEN NULL
        ELSE COALESCE(m.unit_id, matched.unit_id)
    END,
    unit_resolution = CASE
        WHEN m.is_confirmed AND m.unit_id IS NOT NULL THEN 'resolved'
        WHEN matched.symbol_raw IS NULL AND m.unit_id IS NOT NULL THEN 'absent_default'
        WHEN matched.symbol_raw IS NULL THEN 'absent'
        WHEN matched.unit_id IS NULL THEN 'explicit_unresolved'
        ELSE 'resolved'
    END
FROM matched
WHERE m.id = matched.id
"""

_CONFIRMED_KEPT_COUNT = f"""
WITH {_HEADER_MATCH}
SELECT count(*)
FROM matched
JOIN metric_mappings m ON m.id = matched.id
WHERE m.is_confirmed
  AND m.unit_id IS NOT NULL
  AND matched.symbol_raw IS NOT NULL
  AND matched.unit_id IS NULL
"""


def _state_check(column: str, states: tuple[str, ...]) -> str:
    allowed = ",".join(f"'{state}'" for state in states)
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


def _add_state_column(
    table: str, *, states: tuple[str, ...], backfill: Callable[[], None]
) -> None:
    op.add_column(
        table,
        sa.Column("unit_resolution", sa.String(length=20), nullable=True),
    )
    backfill()
    op.alter_column(
        table,
        "unit_resolution",
        nullable=False,
        server_default="absent",
    )
    op.create_check_constraint(
        f"chk_{table}_unit_resolution",
        table,
        _state_check("unit_resolution", states),
    )


def _backfill_mapping_states() -> None:
    """Reconstruct every mapping's unit state and raw symbol from its column header."""
    bind = op.get_bind()
    confirmed_kept = bind.execute(sa.text(_CONFIRMED_KEPT_COUNT)).scalar_one()
    result = bind.execute(sa.text(_MAPPING_BACKFILL))
    counts = bind.execute(
        sa.text("SELECT unit_resolution, count(*) FROM metric_mappings GROUP BY 1")
    ).all()
    logger.warning(
        "Metric mapping state backfill: %s rows, %s; %s confirmed mappings kept the unit "
        "an operator chose against a header that resolves to nothing",
        result.rowcount,
        ", ".join(f"{state}={count}" for state, count in sorted(counts)),
        confirmed_kept,
    )


def _backfill_normalized_states() -> None:
    """Give every normalized row the state its mapping was reconstructed with.

    A row's own columns cannot tell the three shapes apart: the pre-revision pipeline
    wrote ``original_unit_id = mapping.unit_id`` for a real conversion, for an adopted
    default, and for the #634 substitution alike, so ``original_unit_id IS NOT NULL``
    reads as ``resolved`` for all three. A row whose mapping is gone keeps that weaker
    reading, which is all it can support.
    """
    bind = op.get_bind()
    from_mapping = bind.execute(
        sa.text(
            """
            UPDATE measurements_normalized n
            SET unit_resolution = m.unit_resolution
            FROM metric_mappings m
            WHERE m.id = n.metric_mapping_id
            """
        )
    )
    orphaned = bind.execute(
        sa.text(
            f"""
            UPDATE measurements_normalized
            SET unit_resolution = {_NORMALIZED_STATE_CASE}
            WHERE unit_resolution IS NULL
            """
        )
    )
    logger.warning(
        "Normalized state backfill: %s rows from their mapping, %s from their own columns",
        from_mapping.rowcount,
        orphaned.rowcount,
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
              AND {finite}
            """.format(finite=_FINITE_VALUE)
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
    _add_state_column(
        "metric_mappings", states=_MAPPING_STATES, backfill=_backfill_mapping_states
    )
    _add_state_column(
        "measurements_normalized",
        states=_NORMALIZED_STATES,
        backfill=_backfill_normalized_states,
    )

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
