"""Prepared databases a pytest worker keeps so later tests restore them instead of rebuilding.

Every snapshot belongs to the process that took it, so parallel workers never share one.
"""

from __future__ import annotations

import shutil
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from app.db.test_database import (
    TestDatabaseConfig as DatabaseConfig,
)
from app.db.test_database import copy_test_database, drop_disposable_databases

type SnapshotKey = tuple[Any, ...]
type DatabaseSource = Callable[[pytest.FixtureRequest], DatabaseConfig | None]

# Each names the database an integration test starts from, or None for the seeded template.
DATABASE_SOURCES: list[DatabaseSource] = []


@dataclass(frozen=True)
class Snapshot:
    """A database copy, the files stored beside it, and what the builder returned."""

    database: DatabaseConfig
    files: Path
    state: Any


_snapshots: OrderedDict[SnapshotKey, Snapshot] = OrderedDict()
_taken = 0


def find(key: SnapshotKey) -> Snapshot | None:
    """Return the snapshot under ``key`` and keep it from being the next one dropped."""
    if key not in _snapshots:
        return None
    _snapshots.move_to_end(key)
    return _snapshots[key]


def take(
    key: SnapshotKey,
    *,
    working: DatabaseConfig,
    files: Path,
    state: Any,
    limit: int | None = None,
) -> Snapshot:
    """Copy ``working`` under ``key``; the snapshot owns ``files`` from here on.

    ``limit`` bounds the snapshots whose keys share this first element and drops the one
    used longest ago. The caller disposes its own engines first, because PostgreSQL copies
    only a database with no other connection.
    """
    global _taken  # noqa: PLW0603 - numbers the copies of this process

    from app.db.database import engine

    engine.dispose()
    _taken += 1
    database = working.for_sibling_database(f"{working.target.database}_snapshot{_taken}")
    copy_test_database(target=database, source=working)
    _snapshots[key] = Snapshot(database, files, state)
    family = [other for other in _snapshots if other[0] == key[0]]
    if limit is not None and len(family) > limit:
        _drop(family[0])
    return _snapshots[key]


def drop_all() -> None:
    """Drop every snapshot this process took."""
    for key in list(_snapshots):
        _drop(key)


def _drop(key: SnapshotKey) -> None:
    snapshot = _snapshots.pop(key)
    drop_disposable_databases(snapshot.database, [snapshot.database.target.database])
    shutil.rmtree(snapshot.files)
