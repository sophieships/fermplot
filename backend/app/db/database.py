"""Database engine and session configuration."""

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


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
