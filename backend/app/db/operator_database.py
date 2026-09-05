"""Read-only inventory and explicit backup helpers for operator databases."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from app.db.worker_diagnostics import collect_worker_diagnostics

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BACKUP_DIR = BACKEND_ROOT / "backups"
SECRET_QUERY_PARAMETERS = frozenset(
    {"oauth_client_secret", "password", "sslpassword"}
)
MEASUREMENT_LAYER_TABLES = (
    "measurements_raw",
    "measurements_normalized",
    "measurements",
)
DEFAULT_STATEMENT_LIMIT = 20
DEFAULT_STATEMENT_TIMEOUT_MS = 30_000


class OperatorDatabaseError(RuntimeError):
    """Raised when a read-only operator command is not configured safely."""


def inventory(database_url: str) -> dict[str, object]:
    """Return a small read-only inventory of the configured database."""
    with psycopg.connect(_psycopg_dsn(database_url)) as connection:
        connection.read_only = True
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT current_database(), current_user,
                       pg_size_pretty(pg_database_size(current_database()))
                """
            )
            database, role, size = cursor.fetchone()
            cursor.execute(
                """
                SELECT version_num
                FROM alembic_version
                LIMIT 1
                """
            )
            revision_row = cursor.fetchone()
            cursor.execute(
                """
                SELECT relname, n_live_tup
                FROM pg_stat_user_tables
                ORDER BY relname
                """
            )
            tables = {
                table_name: estimated_rows
                for table_name, estimated_rows in cursor.fetchall()
            }
    return {
        "database": database,
        "role": role,
        "size": size,
        "alembic_revision": revision_row[0] if revision_row else None,
        "estimated_rows": tables,
    }


def worker_diagnostics(
    database_url: str, *, warning_seconds: float = 1800,
) -> dict[str, object]:
    """Report expired leases, old worker transactions and blocked audit inserts."""
    if not math.isfinite(warning_seconds) or warning_seconds <= 0:
        raise OperatorDatabaseError("warning_seconds must be positive")
    with psycopg.connect(_psycopg_dsn(database_url)) as connection:
        connection.read_only = True
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('statement_timeout', '5000', true)")
            cursor.execute("SELECT set_config('lock_timeout', '500', true)")
            return collect_worker_diagnostics(cursor, warning_seconds=warning_seconds)


def performance_baseline(
    database_url: str,
    *,
    exact_measurement_counts: bool = False,
    statement_limit: int = DEFAULT_STATEMENT_LIMIT,
    statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    api_processes: int = 1,
    worker_processes: int = 0,
    pool_size: int = 10,
    pool_max_overflow: int = 20,
) -> dict[str, object]:
    """Collect a read-only PostgreSQL performance baseline.

    The report omits the connection target, credentials, bound values and
    statement text. ``exact_measurement_counts`` scans each measurement layer.

    Returns:
        A JSON-serializable database, dataset, relation, index, statement, and
        connection report.

    Raises:
        OperatorDatabaseError: If an option is negative or otherwise unsafe.
        psycopg.Error: If PostgreSQL refuses or times out a baseline query.
    """
    _parse_url(database_url)
    _require_nonnegative("statement_limit", statement_limit)
    if statement_timeout_ms <= 0:
        raise OperatorDatabaseError("statement_timeout_ms must be greater than zero")
    _require_nonnegative("api_processes", api_processes)
    _require_nonnegative("worker_processes", worker_processes)
    _require_nonnegative("pool_size", pool_size)
    _require_nonnegative("pool_max_overflow", pool_max_overflow)

    with psycopg.connect(_psycopg_dsn(database_url)) as connection:
        connection.read_only = True
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(statement_timeout_ms),),
            )
            database = _database_performance_metadata(cursor)
            connections = _connection_inventory(
                cursor,
                server_max_connections=int(database["max_connections"]),
                api_processes=api_processes,
                worker_processes=worker_processes,
                pool_size=pool_size,
                pool_max_overflow=pool_max_overflow,
            )
            relations = _relation_inventory(cursor)
            if exact_measurement_counts:
                _add_exact_measurement_counts(cursor, relations)
            indexes = _index_inventory(cursor)
            dataset = _dataset_inventory(cursor, relations)
            statements = _statement_inventory(cursor, statement_limit)

    return {
        "report_version": 1,
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "database": database,
        "connections": connections,
        "dataset": dataset,
        "relations": relations,
        "indexes": indexes,
        "normalized_statements": statements,
        "redaction": {
            "connection_target_included": False,
            "credentials_included": False,
            "statement_text_included": False,
            "bound_values_included": False,
        },
    }


def _database_performance_metadata(cursor) -> dict[str, object]:
    cursor.execute(
        """
        SELECT current_database(), current_user,
               current_setting('server_version_num')::integer,
               version(),
               pg_database_size(current_database()),
               current_setting('max_connections')::integer,
               current_setting('shared_buffers'),
               current_setting('work_mem'),
               current_setting('effective_cache_size'),
               pg_is_in_recovery(),
               stats_reset
        FROM pg_stat_database
        WHERE datname = current_database()
        """
    )
    row = cursor.fetchone()
    return {
        "database_identity_included": False,
        "role_identity_included": False,
        "server_version_num": row[2],
        "server_version": row[3],
        "size_bytes": row[4],
        "max_connections": row[5],
        "shared_buffers": row[6],
        "work_mem": row[7],
        "effective_cache_size": row[8],
        "in_recovery": row[9],
        "statistics_reset_at": row[10].isoformat() if row[10] else None,
    }


# An ingestion worker's LISTEN connection is opened outside the SQLAlchemy pool, so
# the pool ceiling alone under-counts every worker process by one.
WORKER_LISTENER_CONNECTIONS = 1


def _connection_inventory(
    cursor,
    *,
    server_max_connections: int,
    api_processes: int,
    worker_processes: int,
    pool_size: int,
    pool_max_overflow: int,
) -> dict[str, object]:
    cursor.execute(
        """
        SELECT count(*)::integer,
               count(*) FILTER (WHERE state = 'active')::integer,
               count(*) FILTER (WHERE state = 'idle')::integer,
               count(*) FILTER (WHERE state = 'idle in transaction')::integer
        FROM pg_stat_activity
        WHERE datname = current_database()
        """
    )
    total, active, idle, idle_in_transaction = cursor.fetchone()
    per_process_ceiling = pool_size + pool_max_overflow
    projected_app_ceiling = (
        api_processes * per_process_ceiling
        + worker_processes * (per_process_ceiling + WORKER_LISTENER_CONNECTIONS)
    )
    return {
        "observed": {
            "total": total,
            "active": active,
            "idle": idle,
            "idle_in_transaction": idle_in_transaction,
        },
        "projection": {
            "api_processes": api_processes,
            "worker_processes": worker_processes,
            "pool_size_per_process": pool_size,
            "max_overflow_per_process": pool_max_overflow,
            "connection_ceiling_per_process": per_process_ceiling,
            "listener_connections_per_worker": WORKER_LISTENER_CONNECTIONS,
            "projected_app_connection_ceiling": projected_app_ceiling,
            "server_max_connections": server_max_connections,
            "server_headroom_after_projection": (
                server_max_connections - projected_app_ceiling
            ),
        },
    }


def _relation_inventory(cursor) -> list[dict[str, object]]:
    cursor.execute(
        """
        SELECT stats.schemaname,
               stats.relname,
               stats.n_live_tup::bigint,
               stats.n_dead_tup::bigint,
               stats.seq_scan::bigint,
               stats.idx_scan::bigint,
               stats.last_vacuum,
               stats.last_autovacuum,
               stats.last_analyze,
               stats.last_autoanalyze,
               pg_relation_size(classes.oid),
               pg_indexes_size(classes.oid),
               CASE
                   WHEN classes.reltoastrelid = 0 THEN 0
                   ELSE pg_total_relation_size(classes.reltoastrelid)
               END,
               pg_total_relation_size(classes.oid)
        FROM pg_stat_user_tables AS stats
        JOIN pg_namespace AS namespaces
          ON namespaces.nspname = stats.schemaname
        JOIN pg_class AS classes
          ON classes.relnamespace = namespaces.oid
         AND classes.relname = stats.relname
        ORDER BY pg_total_relation_size(classes.oid) DESC,
                 stats.schemaname,
                 stats.relname
        """
    )
    relations = []
    for row in cursor.fetchall():
        relations.append(
            {
                "schema": row[0],
                "table": row[1],
                "row_count": row[2],
                "row_count_kind": "estimated",
                "dead_rows_estimate": row[3],
                "sequential_scans": row[4],
                "index_scans": row[5],
                "last_vacuum_at": _isoformat(row[6]),
                "last_autovacuum_at": _isoformat(row[7]),
                "last_analyze_at": _isoformat(row[8]),
                "last_autoanalyze_at": _isoformat(row[9]),
                "heap_bytes": row[10],
                "index_bytes": row[11],
                "toast_bytes": row[12],
                "total_bytes": row[13],
            }
        )
    return relations


def _add_exact_measurement_counts(cursor, relations: list[dict[str, object]]) -> None:
    by_name = {
        (relation["schema"], relation["table"]): relation
        for relation in relations
    }
    for table_name in MEASUREMENT_LAYER_TABLES:
        relation = by_name.get(("public", table_name))
        if relation is None:
            continue
        cursor.execute(
            sql.SQL("SELECT count(*)::bigint FROM {}.{}").format(
                sql.Identifier("public"),
                sql.Identifier(table_name),
            )
        )
        relation["row_count"] = cursor.fetchone()[0]
        relation["row_count_kind"] = "exact"


def _index_inventory(cursor) -> list[dict[str, object]]:
    cursor.execute(
        """
        SELECT schemaname, relname, indexrelname,
               pg_relation_size(indexrelid),
               idx_scan::bigint, idx_tup_read::bigint, idx_tup_fetch::bigint
        FROM pg_stat_user_indexes
        ORDER BY pg_relation_size(indexrelid) DESC,
                 schemaname, relname, indexrelname
        """
    )
    return [
        {
            "schema": row[0],
            "table": row[1],
            "index": row[2],
            "size_bytes": row[3],
            "scans": row[4],
            "tuples_read": row[5],
            "tuples_fetched": row[6],
        }
        for row in cursor.fetchall()
    ]


def _dataset_inventory(
    cursor,
    relations: list[dict[str, object]],
) -> dict[str, object]:
    cursor.execute(
        """
        SELECT (SELECT count(*)::bigint FROM workspaces),
               (SELECT count(*)::bigint FROM runs),
               (SELECT count(*)::bigint FROM data_sources),
               (SELECT count(*)::bigint FROM uploaded_files),
               (SELECT coalesce(sum(file_size), 0)::bigint FROM uploaded_files)
        """
    )
    workspace_count, run_count, source_count, upload_count, retained_source_bytes = (
        cursor.fetchone()
    )
    layers = {}
    measurement_total_bytes = 0
    for relation in relations:
        table_name = relation["table"]
        if table_name not in MEASUREMENT_LAYER_TABLES:
            continue
        row_count = int(relation["row_count"])
        total_bytes = int(relation["total_bytes"])
        measurement_total_bytes += total_bytes
        layers[table_name] = {
            "rows": row_count,
            "row_count_kind": relation["row_count_kind"],
            "total_bytes": total_bytes,
            "allocated_bytes_per_row": (
                round(total_bytes / row_count, 2) if row_count else None
            ),
        }
    return {
        "workspace_count": workspace_count,
        "run_count": run_count,
        "data_source_count": source_count,
        "uploaded_file_count": upload_count,
        "retained_source_bytes": retained_source_bytes,
        "retained_source_bytes_per_run_average": (
            round(retained_source_bytes / run_count, 2) if run_count else None
        ),
        "retained_source_bytes_per_source_average": (
            round(retained_source_bytes / source_count, 2) if source_count else None
        ),
        "measurement_layers": layers,
        "measurement_layer_bytes_per_run_average": (
            round(measurement_total_bytes / run_count, 2) if run_count else None
        ),
    }


def _statement_inventory(cursor, limit: int) -> dict[str, object]:
    cursor.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements')"
    )
    available = bool(cursor.fetchone()[0])
    if not available or limit == 0:
        return {
            "available": available,
            "query_text_included": False,
            "statements": [],
        }
    cursor.execute(
        """
        SELECT queryid::text, calls::bigint, rows::bigint,
               total_plan_time, total_exec_time, mean_exec_time,
               shared_blks_hit::bigint, shared_blks_read::bigint,
               temp_blks_read::bigint, temp_blks_written::bigint
        FROM pg_stat_statements
        WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
        ORDER BY total_exec_time DESC, queryid
        LIMIT %s
        """,
        (limit,),
    )
    statements = [
        {
            "query_id": row[0],
            "calls": row[1],
            "rows": row[2],
            "total_plan_ms": round(row[3], 3),
            "total_exec_ms": round(row[4], 3),
            "mean_exec_ms": round(row[5], 3),
            "shared_blocks_hit": row[6],
            "shared_blocks_read": row[7],
            "temp_blocks_read": row[8],
            "temp_blocks_written": row[9],
        }
        for row in cursor.fetchall()
    ]
    return {
        "available": True,
        "query_text_included": False,
        "statements": statements,
    }


def _require_nonnegative(name: str, value: int) -> None:
    if value < 0:
        raise OperatorDatabaseError(f"{name} must be zero or greater")


def _isoformat(value) -> str | None:
    return value.isoformat() if value is not None else None


def backup(
    database_url: str,
    output: Path | None = None,
) -> Path:
    """Create a custom-format pg_dump without changing the source database."""
    target = output or _default_backup_path(database_url)
    target = target.expanduser().resolve()
    if target.exists():
        raise OperatorDatabaseError(f"Backup path already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)

    parsed = _parse_url(database_url)
    if not parsed.username:
        raise OperatorDatabaseError("DATABASE_URL must include a role name")

    command = _backup_command(parsed)
    child_environment = os.environ.copy()
    if parsed.password is not None:
        child_environment["PGPASSWORD"] = parsed.password

    try:
        with target.open("wb") as output_stream:
            completed = subprocess.run(
                command,
                env=child_environment,
                stdout=output_stream,
                check=False,
            )
    except OSError:
        target.unlink(missing_ok=True)
        raise
    if completed.returncode != 0:
        target.unlink(missing_ok=True)
        raise OperatorDatabaseError(
            f"pg_dump failed with exit code {completed.returncode}"
        )
    return target


def _database_url() -> str:
    value = os.getenv("DATABASE_URL")
    if not value:
        raise OperatorDatabaseError("DATABASE_URL is required")
    _parse_url(value)
    return value


def _parse_url(value: str):
    try:
        parsed = make_url(value)
    except ArgumentError as exc:
        raise OperatorDatabaseError("DATABASE_URL must be a valid PostgreSQL URL") from exc
    if not (
        parsed.drivername == "postgres"
        or parsed.drivername == "postgresql"
        or parsed.drivername.startswith("postgresql+")
    ):
        raise OperatorDatabaseError("DATABASE_URL must use PostgreSQL")
    if not parsed.database:
        raise OperatorDatabaseError("DATABASE_URL must include a database name")
    return parsed


def _psycopg_dsn(value: str) -> str:
    parsed = _parse_url(value)
    driver = "postgresql" if parsed.drivername.startswith("postgres") else parsed.drivername
    return parsed.set(drivername=driver).render_as_string(hide_password=False)


def _backup_command(parsed) -> list[str]:
    secret_parameters = SECRET_QUERY_PARAMETERS.intersection(
        key.lower() for key in parsed.query
    )
    if secret_parameters:
        names = ", ".join(sorted(secret_parameters))
        raise OperatorDatabaseError(
            f"DATABASE_URL query contains secret parameter(s): {names}"
        )
    sanitized_url = URL.create(
        drivername="postgresql",
        username=parsed.username,
        host=parsed.host,
        port=parsed.port,
        database=parsed.database,
        query=parsed.query,
    ).render_as_string(hide_password=False)
    return [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        "--dbname",
        sanitized_url,
    ]


def _default_backup_path(database_url: str) -> Path:
    database = unquote(_parse_url(database_url).database)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return DEFAULT_BACKUP_DIR / f"{database}-{timestamp}.dump"


def main() -> int:
    """Run a read-only database operator command."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("inventory", help="print database metadata and row estimates")
    baseline_parser = subparsers.add_parser(
        "performance-baseline",
        help="print a redacted storage, query, and connection performance report",
    )
    baseline_parser.add_argument(
        "--exact-measurement-counts",
        action="store_true",
        help="scan the three measurement layers for exact counts",
    )
    baseline_parser.add_argument(
        "--statement-limit",
        type=int,
        default=DEFAULT_STATEMENT_LIMIT,
    )
    baseline_parser.add_argument(
        "--statement-timeout-ms",
        type=int,
        default=DEFAULT_STATEMENT_TIMEOUT_MS,
    )
    baseline_parser.add_argument("--api-processes", type=int, default=1)
    baseline_parser.add_argument("--worker-processes", type=int, default=0)
    baseline_parser.add_argument("--pool-size", type=int, default=10)
    baseline_parser.add_argument("--pool-max-overflow", type=int, default=20)
    worker_parser = subparsers.add_parser(
        "worker-diagnostics", help="report worker liveness and audit contention without writes",
    )
    worker_parser.add_argument("--warning-seconds", type=float, default=1800)
    backup_parser = subparsers.add_parser("backup", help="write a custom-format pg_dump")
    backup_parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    try:
        database_url = _database_url()
        if args.action == "inventory":
            print(json.dumps(inventory(database_url), indent=2, sort_keys=True))
        elif args.action == "worker-diagnostics":
            print(json.dumps(worker_diagnostics(
                database_url, warning_seconds=args.warning_seconds,
            ), indent=2, sort_keys=True))
        elif args.action == "performance-baseline":
            print(
                json.dumps(
                    performance_baseline(
                        database_url,
                        exact_measurement_counts=args.exact_measurement_counts,
                        statement_limit=args.statement_limit,
                        statement_timeout_ms=args.statement_timeout_ms,
                        api_processes=args.api_processes,
                        worker_processes=args.worker_processes,
                        pool_size=args.pool_size,
                        pool_max_overflow=args.pool_max_overflow,
                    ),
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print(
                backup(
                    database_url,
                    args.output,
                )
            )
    except (OperatorDatabaseError, OSError, psycopg.Error) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
