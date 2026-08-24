"""Shared workspace lock for corpus loading and destructive demo resets."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session


def workspace_lock_key(workspace_id: UUID) -> int:
    """Return the stable signed bigint lock key for one workspace."""
    digest = hashlib.sha256(f"synthetic-corpus:{workspace_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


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
