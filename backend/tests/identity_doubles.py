"""Query doubles for the identity tables, shared by the auth and user suites.

The point of these is what they *refuse* to do. An earlier version compared a
column name and a bound value and then applied equality regardless of the
operator the production code had actually written, and silently skipped any
criterion it could not destructure. Mutation testing showed what that cost:
rewriting the sign-in lookup to ``User.email != email`` — which hands an
attacker a session for somebody else's account — left the whole suite green.

So `matches_criterion` evaluates the real operator against the real column, and
raises on anything it cannot evaluate rather than quietly dropping it.
"""

from __future__ import annotations

import operator
from typing import Any

_SUPPORTED_OPERATORS = {
    operator.eq: operator.eq,
    operator.ne: operator.ne,
}


def matches_criterion(row: Any, criterion: Any) -> bool:
    """Evaluate one SQLAlchemy binary criterion against an in-memory row.

    Args:
        row: The candidate object.
        criterion: A ``Column <op> value`` expression.

    Returns:
        Whether the row satisfies the criterion.

    Raises:
        AssertionError: If the criterion is not a simple column-to-value
            comparison in a supported operator. Failing here is the whole
            point: a double that skips what it cannot read lets the code
            under test filter on the wrong thing and still pass.
    """
    column = getattr(criterion, "left", None)
    bind = getattr(criterion, "right", None)
    key = getattr(column, "key", None)
    comparison = getattr(criterion, "operator", None)

    if key is None or not hasattr(bind, "value"):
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
    return _SUPPORTED_OPERATORS[comparison](getattr(row, key, None), bind.value)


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

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None
