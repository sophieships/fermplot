"""Keep infinities out of measurement values and times.

Revision ID: no_inf_measurements_20260830_01
Revises: lineage_triggers_20260830_01
Create Date: 2026-08-30

An infinity has no JSON representation, so a single stored ``Infinity`` made
``GET /runs/{id}/data`` raise on every request for that run, with no in-product
repair (#649). The CSV parser now rejects such cells, but the parser is one writer
among several; these CHECK constraints make the rule the database's own.

NaN is deliberately still admissible. It is a locked concept in
``docs/contracts/fixtures/run-data-bounded-selection.json`` -- a stored "no reading"
marker that the run-data and summary selectors exclude before counting and bucketing
-- so forbidding it here would make a contract case unrepresentable. PostgreSQL orders
NaN above every other float8 value, including ``Infinity``, so ``NaN <> 'Infinity'``
is true and these comparisons pass NaN through while rejecting both infinities. No
writer creates a NaN: the parsers and the manual-entry schemas reject it outright.

Rows that already hold an infinity are deleted before the constraints are added. They
are not recoverable observations -- the value they claim never occurred in the process
-- and while one is stored the run's data endpoint cannot answer at all. The removed
counts are logged so a deployment records what it dropped. Deletion runs curated first,
then normalized, then raw, so a cascade never removes a row before its own predicate
has been evaluated.

The downgrade exists for disposable migration tests. A durable database is recovered
from backup rather than rolled back through schema history.
"""

import logging

from alembic import op

revision = "no_inf_measurements_20260830_01"
down_revision = "lineage_triggers_20260830_01"
branch_labels = None
depends_on = None

# Alembic configures this logger, so the counts land in the migration output.
logger = logging.getLogger("alembic.runtime.migration")

# (table, column, nullable) for every measurement number that reaches a JSON response.
_CONSTRAINED_COLUMNS = (
    ("measurements", "time_hours", False),
    ("measurements", "value_numeric", True),
    ("measurements_normalized", "time_hours", False),
    ("measurements_normalized", "value_numeric", True),
    ("measurements_raw", "time_hours", True),
    ("measurements_raw", "value_numeric", True),
)

# Curated rows first: deleting a raw row cascades to its normalized children, which in
# turn nulls the curated rows' lineage, and each table has to be judged on its own rows.
_CLEANUP_ORDER = ("measurements", "measurements_normalized", "measurements_raw")


def _bounded(column: str) -> str:
    """SQL for "this float8 column is not an infinity"."""
    return f"{column} <> 'Infinity'::float8 AND {column} <> '-Infinity'::float8"


def _constraint_name(table: str, column: str) -> str:
    """Name one constraint, matching the declaration on the model."""
    return f"chk_{table}_{column}_not_infinite"


def _check_expression(column: str, nullable: bool) -> str:
    """The CHECK body, keeping NULL admissible where the column allows it."""
    return f"{column} IS NULL OR ({_bounded(column)})" if nullable else _bounded(column)


def _violation_predicate(table: str) -> str:
    """WHERE clause matching every row of ``table`` a new constraint would reject."""
    clauses = []
    for constrained_table, column, nullable in _CONSTRAINED_COLUMNS:
        if constrained_table != table:
            continue
        violation = f"NOT ({_bounded(column)})"
        clauses.append(f"({column} IS NOT NULL AND {violation})" if nullable else violation)
    return " OR ".join(clauses)


def upgrade() -> None:
    """Drop rows holding an infinity, then forbid them."""
    connection = op.get_bind()
    for table in _CLEANUP_ORDER:
        result = connection.exec_driver_sql(
            f"DELETE FROM {table} WHERE {_violation_predicate(table)}"
        )
        if result.rowcount:
            logger.warning(
                "Deleted %s infinite row(s) from %s before constraining it",
                result.rowcount,
                table,
            )

    for table, column, nullable in _CONSTRAINED_COLUMNS:
        op.create_check_constraint(
            _constraint_name(table, column),
            table,
            _check_expression(column, nullable),
        )


def downgrade() -> None:
    """Remove the constraints only when rebuilding a disposable test database."""
    for table, column, _ in reversed(_CONSTRAINED_COLUMNS):
        op.drop_constraint(_constraint_name(table, column), table, type_="check")
