"""Database engine and session configuration."""

import logging
import os
from collections.abc import Generator, Iterator
from contextlib import contextmanager, nullcontext
from time import monotonic

from psycopg.errors import LockNotAvailable, QueryCanceled
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session, sessionmaker

from app.core.env import env_int
from app.db.engines import create_utc_engine
from app.db.scientific_read import ScientificReadSession
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE

logger = logging.getLogger(__name__)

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
def scientific_read_session(
    bind: Engine | Connection,
    *,
    operation: str = "scientific_read",
    timeout_ms: int | None = None,
) -> Generator[Session]:
    """Build a complete scientific response in one short, read-only snapshot."""
    effective_timeout_ms = SCIENTIFIC_READ_TIMEOUT_MS if timeout_ms is None else timeout_ms
    started = monotonic()
    checked_out = None
    phase = "checkout"
    try:
        connection_context = bind.connect() if isinstance(bind, Engine) else nullcontext(bind)
        with connection_context as connection:
            checked_out = monotonic()
            phase = "setup"
            connection = connection.execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
            with ScientificReadSession(bind=connection, autoflush=False) as db:
                with transaction_budget(
                    db.connection(),
                    timeout_ms=effective_timeout_ms,
                    statement_timeout_ms=SCIENTIFIC_STATEMENT_TIMEOUT_MS,
                    lock_timeout_ms=SCIENTIFIC_LOCK_TIMEOUT_MS,
                ):
                    phase = "read"
                    yield db
                    phase = "commit"
                    db.commit()
    except (
        TransactionBudgetExceeded,
        PoolTimeout,
        DBAPIError,
        LockNotAvailable,
        QueryCanceled,
    ) as exc:
        error = exc.orig if isinstance(exc, DBAPIError) else exc
        sqlstate = getattr(error, "sqlstate", None)
        if isinstance(exc, TransactionBudgetExceeded):
            cause = "transaction_budget"
        elif isinstance(exc, PoolTimeout) and phase == "checkout":
            cause = "pool_timeout"
        elif sqlstate == "57014":
            cause = "statement_timeout"
        elif sqlstate == "55P03":
            cause = "lock_timeout"
        else:
            raise
        ended = monotonic()
        logger.warning(
            "scientific_read_unavailable operation=%s phase=%s cause=%s sqlstate=%s "
            "checkout_ms=%.1f elapsed_ms=%.1f",
            operation,
            phase,
            cause,
            sqlstate or "none",
            ((checked_out or ended) - started) * 1000,
            (ended - started) * 1000,
        )
        raise ScientificReadUnavailable() from exc
