"""Read-only inventory and explicit backup helpers for operator databases."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote

import psycopg
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BACKUP_DIR = BACKEND_ROOT / "backups"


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


def backup(
    database_url: str,
    output: Path | None = None,
    *,
    container: str | None = None,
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

    command = _backup_command(parsed, container)
    child_environment = os.environ.copy()
    if parsed.password is not None:
        child_environment["PGPASSWORD"] = unquote(parsed.password)
    sslmode = parsed.query.get("sslmode")
    if sslmode:
        child_environment["PGSSLMODE"] = sslmode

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


def _backup_command(parsed, container: str | None) -> list[str]:
    common = [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        "--username",
        unquote(parsed.username),
        "--dbname",
        unquote(parsed.database),
    ]
    if container:
        # Passing only the environment-variable name keeps the password out of
        # process arguments while Docker copies its value into the container.
        return ["docker", "exec", "--env", "PGPASSWORD", container, *common]
    return [
        *common,
        "--host",
        parsed.host or "localhost",
        "--port",
        str(parsed.port or 5432),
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
    backup_parser = subparsers.add_parser("backup", help="write a custom-format pg_dump")
    backup_parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    try:
        database_url = _database_url()
        if args.action == "inventory":
            print(json.dumps(inventory(database_url), indent=2, sort_keys=True))
        else:
            print(
                backup(
                    database_url,
                    args.output,
                    container=os.getenv("FERMPLOT_DB_CONTAINER") or None,
                )
            )
    except (OperatorDatabaseError, OSError, psycopg.Error) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
