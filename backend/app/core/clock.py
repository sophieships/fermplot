"""The application clock and the database clocks every deadline is measured on."""

from datetime import datetime, timezone

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.orm import Session


def utc_now() -> datetime:
    """Return this host's wall-clock time in UTC, for a time no deadline is measured on."""
    return datetime.now(timezone.utc)


def statement_time() -> ColumnElement[datetime]:
    """Return the database instant at the statement that reads it.

    ``statement_timestamp()`` rather than ``now()``: a check made late in a transaction
    must see a lapse that happened after the transaction began.
    """
    return func.statement_timestamp()


def clock_time() -> ColumnElement[datetime]:
    """Return the database wall clock at the moment the statement evaluates it.

    ``clock_timestamp()``: a stamp an ``UPDATE`` writes after waiting for its row lock
    must not predate that wait.
    """
    return func.clock_timestamp()


def database_now(db: Session) -> datetime:
    """Read the database wall clock at this instant, after any lock wait so far."""
    timestamp = db.scalar(select(clock_time()))
    if timestamp is None:
        raise ValueError("The database clock returned no timestamp")
    return timestamp


def transaction_time() -> ColumnElement[datetime]:
    """Return this transaction's database start instant as SQL, ``now()``."""
    return func.now()


def transaction_now(db: Session) -> datetime:
    """Return this transaction's database start instant.

    ``now()``, so every check inside one transaction reads the same moment.
    """
    return db.execute(text("SELECT now()")).scalar_one()
