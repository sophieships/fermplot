"""Read the timezone-aware UTC wall clock for service and worker timestamps."""

from datetime import datetime, timezone

from sqlalchemy import ColumnElement, func


def utc_now() -> datetime:
    """Return the current wall-clock time in UTC."""
    return datetime.now(timezone.utc)


def database_clock() -> ColumnElement[datetime]:
    """Return the database instant at the statement that reads it.

    ``statement_timestamp()`` rather than ``now()``: a check made late in a transaction
    must see a lapse that happened after the transaction began.
    """
    return func.statement_timestamp()
