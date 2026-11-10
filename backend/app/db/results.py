"""Reading what a statement did from its result."""

from typing import Any

from sqlalchemy import CursorResult, Result


def affected_rows(result: Result[Any]) -> int:
    """Return how many rows an UPDATE or DELETE matched.

    Raises:
        TypeError: The result came from no cursor, so it carries no row count.
    """
    if not isinstance(result, CursorResult):
        raise TypeError("Only a statement run on a cursor reports a row count")
    return result.rowcount
