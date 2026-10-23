"""Shared workspace lock for corpus loading and destructive demo resets."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex


def workspace_lock_key(workspace_id: UUID) -> int:
    """Return the stable signed bigint lock key for one workspace."""
    digest = sha256_hex(f"synthetic-corpus:{workspace_id}".encode())
    return int.from_bytes(bytes.fromhex(digest[:16]), "big", signed=True)


@contextmanager
def workspace_corpus_lock(db: Session, workspace_id: UUID) -> Iterator[None]:
    """Serialize corpus loads and resets for one PostgreSQL workspace."""
    if db.get_bind().dialect.name != "postgresql":
        yield
        return

    lock_key = workspace_lock_key(workspace_id)
    connection: Connection = db.get_bind().connect()
    try:
        connection.execute(select(func.pg_advisory_lock(lock_key)))
        connection.commit()
        yield
    finally:
        try:
            connection.execute(select(func.pg_advisory_unlock(lock_key)))
            connection.commit()
        finally:
            connection.close()
