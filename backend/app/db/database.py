"""Database engine and session configuration for the backend.

This module requires the ``DATABASE_URL`` environment variable to be set to a
valid Postgres DSN, for example:

    postgresql+psycopg://user:pass@host:5432/dbname

Sphinx docs set a placeholder during build to allow importing modules without
an active database connection.
"""

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Strictly require a DATABASE_URL (Postgres) — no SQLite fallback
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is not set. Configure a Postgres DSN, e.g. "
        "postgresql+psycopg://user:pass@host:5432/dbname"
    )

# Configure engine (no SQLite-specific args)
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    """Yield a SQLAlchemy session and ensure it is closed after use.

    Yields:
        sqlalchemy.orm.Session: Database session bound to the configured engine.
        The session is always closed on exit.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

from app.models.base import \
    Base  # Ensure models are imported for Alembic's metadata
