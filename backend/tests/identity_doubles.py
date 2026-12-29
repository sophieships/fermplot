"""Identity rows and query doubles, shared by the auth and user suites.

`matches_criterion` evaluates the real operator against the real column and raises on
anything it cannot evaluate: a double that skips a criterion cannot fail when the code
stops filtering (a `User.email != email` sign-in lookup once left the suite green).
"""

from __future__ import annotations

import operator
from typing import Any

from sqlalchemy.orm.exc import MultipleResultsFound, NoResultFound
from sqlalchemy.sql import operators as sql_operators
from sqlalchemy.sql.elements import BindParameter, False_, Null, True_

# `col.is_(True)` and `col == True` mean the same thing to a row in memory; what
# matters is that the double notices when the production code stops asking.
_SUPPORTED_OPERATORS = {
    operator.eq: operator.eq,
    operator.ge: lambda actual, expected: (
        actual is not None and expected is not None and actual >= expected
    ),
    operator.ne: operator.ne,
    sql_operators.is_: operator.eq,
    sql_operators.is_not: operator.ne,
    sql_operators.in_op: lambda actual, expected: actual in expected,
}


class JoinedRow:
    """One row of a join, addressed by the table each column belongs to."""

    def __init__(self, **entities_by_table: Any):
        self._by_table = entities_by_table

    def value_for(self, table_name: str, key: str) -> Any:
        """Return one column's value from the side of the join that owns it."""
        if table_name not in self._by_table:
            raise AssertionError(
                f"Join double has no {table_name!r} side; it holds "
                f"{sorted(self._by_table)}. Extend the double rather than "
                "loosening the code under test."
            )
        return getattr(self._by_table[table_name], key, None)


def _expected_value(bind: Any) -> Any:
    """Return the literal a criterion compares against."""
    if isinstance(bind, BindParameter):
        return bind.value
    if isinstance(bind, True_):
        return True
    if isinstance(bind, False_):
        return False
    if isinstance(bind, Null):
        return None
    raise AssertionError(f"Query double cannot read the right-hand side {bind!r} of a criterion.")


def matches_criterion(row: Any, criterion: Any) -> bool:
    """Evaluate one SQLAlchemy binary criterion against an in-memory row.

    Raises:
        AssertionError: The criterion is not a supported column-to-value comparison.
            A double that skips what it cannot read lets the code under test pass.
    """
    column = getattr(criterion, "left", None)
    bind = getattr(criterion, "right", None)
    key = getattr(column, "key", None)
    comparison = getattr(criterion, "operator", None)

    if key is None or bind is None:
        raise AssertionError(
            f"Query double cannot evaluate {criterion!r}: it is not a "
            "column-to-value comparison. Extend the double rather than "
            "loosening the code under test."
        )
    if comparison not in _SUPPORTED_OPERATORS:
        raise AssertionError(
            f"Query double does not implement operator {comparison!r} on column "
            f"{key!r}. Add it here so the criterion is actually evaluated."
        )

    if isinstance(row, JoinedRow):
        table = getattr(column, "table", None)
        table_name = getattr(table, "name", None)
        if table_name is None:
            raise AssertionError(f"Cannot tell which table {key!r} belongs to")
        actual = row.value_for(table_name, key)
    else:
        actual = getattr(row, key, None)

    return _SUPPORTED_OPERATORS[comparison](actual, _expected_value(bind))


class FakeQuery:
    """Chainable query double over one in-memory table."""

    def __init__(self, rows):
        self._rows = list(rows)

    def filter(self, *criteria):
        rows = self._rows
        for criterion in criteria:
            rows = [row for row in rows if matches_criterion(row, criterion)]
        return FakeQuery(rows)

    def join(self, *_args, **_kwargs):
        return self

    def order_by(self, *_args):
        return self

    def populate_existing(self):
        # This double has no identity-map cache; concurrency is tested in PostgreSQL.
        return self

    def with_for_update(self, **_lock_options):
        # Sequential unit cases share one in-memory row; PostgreSQL tests prove locking.
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def one(self):
        if not self._rows:
            raise NoResultFound()
        if len(self._rows) != 1:
            raise MultipleResultsFound()
        return self._rows[0]

    def update(self, values, synchronize_session="auto"):
        for row in self._rows:
            for column, value in values.items():
                setattr(row, column.key, value)
        return len(self._rows)
