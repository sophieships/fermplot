"""Repair database privileges for the least-privilege application role."""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit, urlunsplit

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow


@dataclass(frozen=True)
class AppRoleRepairResult:
    """Outcome of an application-role repair attempt."""

    role_name: str
    database_name: str
    skipped: bool = False
    reason: str | None = None


@dataclass(frozen=True)
class _RoleConfig:
    role_name: str
    role_password: str
    database_name: str
    owner_role_name: str


class AppRoleRepairError(RuntimeError):
    """Raised when role repair cannot derive safe database credentials."""


def ensure_app_role(app_dsn: str, migration_dsn: str) -> AppRoleRepairResult:
    """Create or repair the application role used by the runtime DSN."""
    config = _parse_role_config(app_dsn, migration_dsn)
    if config.role_name == config.owner_role_name:
        return AppRoleRepairResult(
            role_name=config.role_name,
            database_name=config.database_name,
            skipped=True,
            reason="application DSN uses the owner role",
        )

    admin_dsn = _to_psycopg_dsn(migration_dsn)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (config.role_name,))
            if cur.fetchone() is None:
                cur.execute(
                    sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(
                        sql.Identifier(config.role_name),
                        sql.Literal(config.role_password),
                    )
                )
            else:
                cur.execute(
                    sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                        sql.Identifier(config.role_name),
                        sql.Literal(config.role_password),
                    )
                )

            _grant_runtime_privileges(cur, config)
            _revoke_audit_mutation_privileges(cur, config.role_name)

    return AppRoleRepairResult(
        role_name=config.role_name,
        database_name=config.database_name,
    )


def _parse_role_config(app_dsn: str, migration_dsn: str) -> _RoleConfig:
    app = urlsplit(app_dsn)
    migration = urlsplit(migration_dsn)

    role_name = unquote(app.username or "")
    role_password = app.password
    database_name = unquote(app.path.lstrip("/").split("/", 1)[0])
    owner_role_name = unquote(migration.username or "")

    if not role_name:
        raise AppRoleRepairError("DATABASE_URL must include an application role name")
    if role_password is None:
        raise AppRoleRepairError("DATABASE_URL must include an application role password")
    if not database_name:
        raise AppRoleRepairError("DATABASE_URL must include a database name")
    if not owner_role_name:
        raise AppRoleRepairError("MIGRATION_DATABASE_URL must include an owner role name")

    return _RoleConfig(
        role_name=role_name,
        role_password=unquote(role_password),
        database_name=database_name,
        owner_role_name=owner_role_name,
    )


def _to_psycopg_dsn(dsn: str) -> str:
    parsed = urlsplit(dsn)
    scheme = parsed.scheme
    if scheme.startswith("postgresql+"):
        scheme = "postgresql"
    elif scheme == "postgres":
        scheme = "postgresql"
    return urlunsplit((scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment))


def _grant_runtime_privileges(cur: psycopg.Cursor[TupleRow], config: _RoleConfig) -> None:
    role = sql.Identifier(config.role_name)
    cur.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(config.database_name),
            role,
        )
    )
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    cur.execute(
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}"
        ).format(role)
    )
    cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(role))
    cur.execute(
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            "GRANT SELECT, INSERT ON TABLES TO {}"
        ).format(role)
    )
    cur.execute(
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            "GRANT USAGE, SELECT ON SEQUENCES TO {}"
        ).format(role)
    )


def _revoke_audit_mutation_privileges(cur: psycopg.Cursor[TupleRow], role_name: str) -> None:
    cur.execute(
        """
        SELECT tablename
        FROM pg_tables
        WHERE schemaname = 'public'
          AND (
            tablename = 'audit_idempotency_keys'
            OR tablename = 'audit_logs'
            OR tablename LIKE 'audit_logs\\_%' ESCAPE '\\'
          )
        """
    )
    audit_tables = [row[0] for row in cur.fetchall()]
    for table_name in audit_tables:
        cur.execute(
            sql.SQL("REVOKE UPDATE, DELETE ON TABLE {} FROM {}").format(
                sql.Identifier("public", table_name),
                sql.Identifier(role_name),
            )
        )


def main() -> None:
    """Repair the application role from Docker entrypoint environment."""
    app_dsn = os.getenv("DATABASE_URL")
    migration_dsn = os.getenv("MIGRATION_DATABASE_URL")
    if not app_dsn or not migration_dsn:
        print("Skipping application role repair: DATABASE_URL or MIGRATION_DATABASE_URL missing")
        return

    result = ensure_app_role(app_dsn=app_dsn, migration_dsn=migration_dsn)
    if result.skipped:
        print(f"Skipping application role repair: {result.reason}")
        return

    print(
        "Ensured application database role "
        f"{result.role_name!r} for database {result.database_name!r}"
    )


if __name__ == "__main__":
    main()
