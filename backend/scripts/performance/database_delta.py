"""Measure WAL and relation growth around a guarded disposable-database command."""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import psycopg
from sqlalchemy.engine import make_url

from app.db.routing_guard import without_libpq_routing_environment
from app.db.test_database import (
    TestDatabaseConfig,
    validate_test_database_environment,
)


@dataclass(frozen=True)
class DatabaseSnapshot:
    """Private before/after counters used to derive a redacted delta."""

    wal_lsn: str
    database_bytes: int
    relations: dict[str, int]


def _psycopg_dsn(database_url: str) -> str:
    parsed = make_url(database_url)
    return parsed.set(drivername="postgresql").render_as_string(hide_password=False)


def _snapshot(config: TestDatabaseConfig) -> DatabaseSnapshot:
    with without_libpq_routing_environment():
        with psycopg.connect(_psycopg_dsn(config.database_url)) as connection:
            connection.read_only = True
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_current_wal_lsn()::text, pg_database_size(current_database())"
                )
                counters = cursor.fetchone()
                if counters is None:
                    raise RuntimeError("Postgres did not return the WAL LSN and database size")
                wal_lsn, database_bytes = counters
                cursor.execute(
                    """
                    SELECT stats.schemaname || '.' || stats.relname,
                           pg_total_relation_size(classes.oid)
                    FROM pg_stat_user_tables AS stats
                    JOIN pg_namespace AS namespaces
                      ON namespaces.nspname = stats.schemaname
                    JOIN pg_class AS classes
                      ON classes.relnamespace = namespaces.oid
                     AND classes.relname = stats.relname
                    ORDER BY stats.schemaname, stats.relname
                    """
                )
                relations = {name: size for name, size in cursor.fetchall()}
    return DatabaseSnapshot(
        wal_lsn=wal_lsn,
        database_bytes=database_bytes,
        relations=relations,
    )


def _wal_delta(config: TestDatabaseConfig, before: str, after: str) -> int:
    with without_libpq_routing_environment():
        with psycopg.connect(_psycopg_dsn(config.database_url)) as connection:
            connection.read_only = True
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_wal_lsn_diff(%s::pg_lsn, %s::pg_lsn)::bigint",
                    (after, before),
                )
                delta = cursor.fetchone()
                if delta is None:
                    raise RuntimeError("Postgres did not return the WAL delta")
                return int(delta[0])


def _report(
    config: TestDatabaseConfig,
    before: DatabaseSnapshot,
    after: DatabaseSnapshot,
    *,
    return_code: int,
) -> dict[str, Any]:
    relation_names = sorted(before.relations.keys() | after.relations.keys())
    return {
        "report_version": 1,
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "database_target_included": False,
        "command_included": False,
        "command_return_code": return_code,
        "wal_bytes": _wal_delta(config, before.wal_lsn, after.wal_lsn),
        "database_growth_bytes": after.database_bytes - before.database_bytes,
        "relation_growth_bytes": {
            name: after.relations.get(name, 0) - before.relations.get(name, 0)
            for name in relation_names
            if after.relations.get(name, 0) != before.relations.get(name, 0)
        },
    }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="Command to run after -- with guarded test-database environment",
    )
    args = parser.parse_args()
    if args.command[:1] == ["--"]:
        args.command = args.command[1:]
    if not args.command:
        parser.error("a command is required after --")
    return args


def main() -> int:
    """Run one guarded workload and print its redacted database deltas."""
    args = _parse_args()
    config = validate_test_database_environment()
    before = _snapshot(config)
    completed = subprocess.run(
        args.command,
        env=config.child_environment(),
        check=False,
    )
    after = _snapshot(config)
    print(
        json.dumps(
            _report(
                config,
                before,
                after,
                return_code=completed.returncode,
            ),
            indent=2,
            sort_keys=True,
        )
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
