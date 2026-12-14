"""Database engine and session configuration."""

import os
from collections.abc import Generator, Iterator
from contextlib import contextmanager, nullcontext

from fastapi import Depends
from psycopg.errors import LockNotAvailable, QueryCanceled
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.core.env import env_int
from app.db.engines import create_utc_engine
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE

SCIENTIFIC_READ_TIMEOUT_MS = 10_000
SCIENTIFIC_STATEMENT_TIMEOUT_MS = 5_000
SCIENTIFIC_LOCK_TIMEOUT_MS = 250


class ScientificReadUnavailable(Refusal):
    """Scientific preparation exhausted its transaction or contention budget."""

    def __init__(self) -> None:
        super().__init__(
            RefusalKind.UNAVAILABLE,
            "scientific_read_unavailable",
            headers={**NO_STORE, "Retry-After": "1"},
        )


DATABASE_URL = os.getenv("DATABASE_URL")
if DATABASE_URL in (None, ""):
    raise RuntimeError(
        "DATABASE_URL is not set. Configure a Postgres DSN, e.g. "
        "postgresql+psycopg://user:pass@host:5432/dbname"
    )

POOL_SIZE = env_int("POOL_SIZE", default=10, minimum=None, blank="parse")
POOL_MAX_OVERFLOW = env_int("POOL_MAX_OVERFLOW", default=20, minimum=None, blank="parse")
POOL_TIMEOUT = env_int("POOL_TIMEOUT", default=30, minimum=None, blank="parse")

engine = create_utc_engine(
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


def get_db() -> Iterator[Session]:
    """Yield a SQLAlchemy session and ensure it is closed after use."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def scientific_read_session(bind: Engine | Connection) -> Generator[Session]:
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


def get_scientific_db(db: Session = Depends(get_db)) -> Iterator[Session]:
    """Yield a snapshot independent of the authentication transaction."""
    bind = db.get_bind()
    # Holding an authorization connection while waiting for another can exhaust the pool.
    db.close()
    with scientific_read_session(bind) as snapshot:
        yield snapshot
