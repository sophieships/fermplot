"""Database engine and session configuration."""

import os
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext

from fastapi import HTTPException
from psycopg.errors import LockNotAvailable, QueryCanceled
from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.core.http import NO_STORE
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget

SCIENTIFIC_READ_TIMEOUT_MS = 10_000
SCIENTIFIC_STATEMENT_TIMEOUT_MS = 5_000
SCIENTIFIC_LOCK_TIMEOUT_MS = 250


class ScientificReadUnavailable(Exception):
    """Scientific preparation exhausted its transaction or contention budget."""


def _get_int_env(name: str, default: int) -> int:
    """Read an integer environment variable with a default fallback."""
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc


DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is not set. Configure a Postgres DSN, e.g. "
        "postgresql+psycopg://user:pass@host:5432/dbname"
    )

POOL_SIZE = _get_int_env("POOL_SIZE", 10)
POOL_MAX_OVERFLOW = _get_int_env("POOL_MAX_OVERFLOW", 20)
POOL_TIMEOUT = _get_int_env("POOL_TIMEOUT", 30)

engine = create_engine(
    DATABASE_URL,
    pool_size=POOL_SIZE,
    max_overflow=POOL_MAX_OVERFLOW,
    pool_timeout=POOL_TIMEOUT,
    pool_pre_ping=True,
    # Without this a DBAPI error logs every bound value, including Argon2
    # password hashes from `users.password_hash`.
    hide_parameters=True,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    """Yield a SQLAlchemy session and ensure it is closed after use."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def scientific_read_session(bind: Engine | Connection) -> Iterator[Session]:
    """Build a complete scientific response in one short, read-only snapshot."""
    try:
        connection_context = bind.connect() if isinstance(bind, Engine) else nullcontext(bind)
        with connection_context as connection:
            connection = connection.execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
            with Session(bind=connection, autoflush=False) as db:
                with transaction_budget(
                    db.connection(),
                    timeout_ms=SCIENTIFIC_READ_TIMEOUT_MS,
                    statement_timeout_ms=SCIENTIFIC_STATEMENT_TIMEOUT_MS,
                    lock_timeout_ms=SCIENTIFIC_LOCK_TIMEOUT_MS,
                ):
                    yield db
                    db.commit()
    except TransactionBudgetExceeded as exc:
        raise ScientificReadUnavailable() from exc
    except DBAPIError as exc:
        if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
            raise ScientificReadUnavailable() from exc
        raise


def get_scientific_db() -> Iterator[Session]:
    """Yield a snapshot independent of the authentication transaction."""
    try:
        with scientific_read_session(engine) as db:
            yield db
    except ScientificReadUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "scientific_read_unavailable"},
            headers={**NO_STORE, "Retry-After": "1"},
        ) from exc
