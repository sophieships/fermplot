"""Guarded rebuild workflow for disposable local development databases."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import psycopg
from alembic.config import Config
from alembic.script import ScriptDirectory
from psycopg import sql
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session

from app.services.retained_storage import assert_no_retained_evidence, retained_file_exclusion
from app.services.upload_storage import DEFAULT_UPLOAD_STORAGE_DIR

BACKEND_ROOT = Path(__file__).resolve().parents[2]
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "db"})
_DEVELOPMENT_DATABASES = frozenset({"fermplot"})
_DATA_PROFILES = frozenset({"none", "minimal", "demo", "scale"})
_ROUTING_QUERY_KEYS = frozenset(
    {"database", "dbname", "host", "hostaddr", "port", "service"}
)
_LIBPQ_ROUTING_ENVIRONMENT = frozenset(
    {
        "PGDATABASE",
        "PGHOST",
        "PGHOSTADDR",
        "PGPASSFILE",
        "PGPASSWORD",
        "PGPORT",
        "PGSERVICE",
        "PGSERVICEFILE",
        "PGUSER",
    }
)
_TRUE = re.compile(r"^true$", re.IGNORECASE)
_RETAINED_EVIDENCE_REVISION = "retained_inputs_20260905_01"
_RETAINED_EVIDENCE_TABLE = "scientific_input_manifests"


class DevelopmentDatabaseSafetyError(RuntimeError):
    """Raised before an unsafe development database operation can connect."""


@dataclass(frozen=True)
class DevelopmentDatabaseTarget:
    """Validated local database identity and owner role."""

    host: str
    port: int
    database: str
    owner_role: str


@dataclass(frozen=True)
class DevelopmentDatabaseConfig:
    """Explicit application and owner URLs for one disposable dev database."""

    database_url: str
    migration_database_url: str
    target: DevelopmentDatabaseTarget
    upload_path: Path | None

    def child_environment(
        self,
        environ: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Return a child environment without ambient libpq routing aliases."""
        child = dict(os.environ if environ is None else environ)
        for variable_name in _LIBPQ_ROUTING_ENVIRONMENT:
            child.pop(variable_name, None)
        child["ENV"] = "development"
        child["WORKSPACE_ENFORCEMENT_ENABLED"] = "true"
        child["DATABASE_URL"] = self.database_url
        child["MIGRATION_DATABASE_URL"] = self.migration_database_url
        return child


def validate_development_database_environment(
    environ: Mapping[str, str] | None = None,
) -> tuple[DevelopmentDatabaseConfig, str]:
    """Validate the rebuild target and profile without opening a socket."""
    values = os.environ if environ is None else environ
    if values.get("ENV") != "development":
        raise DevelopmentDatabaseSafetyError("ENV must be exactly 'development'")
    if not _TRUE.fullmatch(values.get("WORKSPACE_ENFORCEMENT_ENABLED", "")):
        raise DevelopmentDatabaseSafetyError(
            "WORKSPACE_ENFORCEMENT_ENABLED must be true"
        )

    database_url = _required(values, "DATABASE_URL")
    migration_database_url = _required(values, "MIGRATION_DATABASE_URL")
    app_url, app_target = _parse_url("DATABASE_URL", database_url)
    owner_url, owner_target = _parse_url(
        "MIGRATION_DATABASE_URL", migration_database_url
    )
    if app_target[:3] != owner_target[:3]:
        raise DevelopmentDatabaseSafetyError(
            "DATABASE_URL and MIGRATION_DATABASE_URL must target the same host, "
            "port, and database"
        )
    host, port, database, _ = app_target
    if host not in _LOCAL_HOSTS:
        raise DevelopmentDatabaseSafetyError(
            f"development database host {host!r} is not an allowed local host"
        )
    if database not in _DEVELOPMENT_DATABASES:
        raise DevelopmentDatabaseSafetyError(
            f"development database name {database!r} is not allowed"
        )
    owner_role = owner_target[3]
    profile = values.get("DEV_DATA_PROFILE", "minimal")
    if profile not in _DATA_PROFILES:
        raise DevelopmentDatabaseSafetyError(
            "DEV_DATA_PROFILE must be one of: none, minimal, demo, scale"
        )

    upload_path = _validate_upload_path(values.get("UPLOAD_STORAGE_DIR"))
    return (
        DevelopmentDatabaseConfig(
            database_url=database_url,
            migration_database_url=migration_database_url,
            target=DevelopmentDatabaseTarget(
                host=host,
                port=port,
                database=database,
                owner_role=owner_role,
            ),
            upload_path=upload_path,
        ),
        profile,
    )


def reset_development_database(config: DevelopmentDatabaseConfig) -> None:
    """Drop and recreate only the fully validated development target."""
    _dispose_loaded_application_engine()
    with _without_libpq_routing_environment():
        with psycopg.connect(_admin_dsn(config), autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = %s AND pid <> pg_backend_pid()
                    """,
                    (config.target.database,),
                )
                cursor.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {}").format(
                        sql.Identifier(config.target.database)
                    )
                )
                cursor.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(
                        sql.Identifier(config.target.database),
                        sql.Identifier(config.target.owner_role),
                    )
                )


def rebuild_development_database(
    config: DevelopmentDatabaseConfig,
    profile: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Recreate, migrate, seed, and optionally load the development database."""
    environment = config.child_environment(environ)
    environment["DEV_DATA_PROFILE"] = profile
    upload_root = _effective_upload_root(config, environment)
    with retained_file_exclusion(upload_root, whole_volume=True):
        refuse_pinned_development_database(config, upload_root)
        reset_development_database(config)
        _clear_uploads(config.upload_path)
    _run([sys.executable, "-m", "alembic", "upgrade", "head"], environment)
    _run([sys.executable, "-m", "app.db.app_role"], environment)

    # Readiness refuses an empty metric catalog, so the catalog is seeded first.
    owner_environment = dict(environment)
    owner_environment["DATABASE_URL"] = config.migration_database_url
    _run([sys.executable, "-m", "app.db.seeds.runner", "metrics"], owner_environment)

    _run([sys.executable, "-m", "app.db.workspace_readiness"], environment)
    _run([sys.executable, "-m", "app.db.seeds.runner", "development"], environment)
    if profile != "none":
        _run(_corpus_command("sandbox", "development-sandbox"), environment)
    if profile == "demo":
        _run(_corpus_command("company-preview", "fictional-company-history"), environment)
    elif profile == "scale":
        _run(_corpus_command("company-full", "fictional-company-history"), environment)


def _effective_upload_root(
    config: DevelopmentDatabaseConfig, environment: Mapping[str, str]
) -> Path:
    """The upload root the child processes will write, which the rebuild must fence."""
    configured = _upload_path(environment.get("UPLOAD_STORAGE_DIR"))
    if configured != config.upload_path:
        raise DevelopmentDatabaseSafetyError(
            "UPLOAD_STORAGE_DIR differs between the validated configuration and the child "
            "environment"
        )
    return configured if configured is not None else DEFAULT_UPLOAD_STORAGE_DIR.resolve()


def refuse_pinned_development_database(
    config: DevelopmentDatabaseConfig, upload_root: Path
) -> None:
    """Refuse to drop a development database that still pins retained scientific evidence.

    Only the retained schema itself can prove nothing is pinned: a database that never
    got the retained revision is inspected by its Alembic position, and any other
    shape refuses rather than being read as empty.

    Raises:
        DevelopmentDatabaseSafetyError: The database is at or past the retained revision
            without its tables, at a revision Alembic does not know, or measured on a
            volume other than ``upload_root``.
        RetainedStorageError: A manifest, blob or uncertain scalar reservation exists.
    """
    with _without_libpq_routing_environment():
        if not _target_database_exists(config):
            return
        engine = create_engine(config.migration_database_url)
        try:
            with Session(engine) as db:
                tables = set(inspect(db.connection()).get_table_names())
                if _RETAINED_EVIDENCE_TABLE in tables:
                    measured = db.execute(
                        text("SELECT volume_device FROM retained_storage_capacity WHERE id = 1")
                    ).scalar()
                    if measured is not None and measured != upload_root.stat().st_dev:
                        raise DevelopmentDatabaseSafetyError(
                            f"retained capacity was measured on another volume than {upload_root}"
                        )
                    assert_no_retained_evidence(db)
                    return
                versions = (
                    list(db.execute(text("SELECT version_num FROM alembic_version")).scalars())
                    if "alembic_version" in tables
                    else []
                )
        finally:
            engine.dispose()
    _require_pre_retained_revision(versions)


def _target_database_exists(config: DevelopmentDatabaseConfig) -> bool:
    with psycopg.connect(_admin_dsn(config), autocommit=True) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (config.target.database,)
            )
            return cursor.fetchone() is not None


def _require_pre_retained_revision(versions: Sequence[str]) -> None:
    alembic = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    earlier = {
        revision.revision
        for revision in ScriptDirectory.from_config(alembic).iterate_revisions(
            _RETAINED_EVIDENCE_REVISION, "base"
        )
    } - {_RETAINED_EVIDENCE_REVISION}
    unexplained = [version for version in versions if version not in earlier]
    if unexplained:
        raise DevelopmentDatabaseSafetyError(
            f"database lacks {_RETAINED_EVIDENCE_TABLE} at Alembic revision(s) "
            f"{', '.join(unexplained)}; refusing to drop what may pin retained evidence"
        )


def _run(command: Sequence[str], environment: Mapping[str, str]) -> None:
    subprocess.run(
        list(command),
        cwd=BACKEND_ROOT,
        env=dict(environment),
        check=True,
    )


def _corpus_command(profile: str, workspace: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "scripts.synth_data.demo_data",
        "bootstrap",
        "--profile",
        profile,
        "--workspace",
        workspace,
        "--actor",
        "local-dev-db-rebuild",
    ]


def _required(values: Mapping[str, str], name: str) -> str:
    value = values.get(name)
    if not value:
        raise DevelopmentDatabaseSafetyError(f"{name} is required")
    return value


def _parse_url(
    variable_name: str,
    value: str,
) -> tuple[URL, tuple[str, int, str, str]]:
    try:
        parsed = make_url(value)
    except ArgumentError as exc:
        raise DevelopmentDatabaseSafetyError(
            f"{variable_name} must be a valid PostgreSQL URL"
        ) from exc
    if not (
        parsed.drivername in {"postgres", "postgresql"}
        or parsed.drivername.startswith("postgresql+")
    ):
        raise DevelopmentDatabaseSafetyError(
            f"{variable_name} must use a PostgreSQL driver"
        )
    if not parsed.host or not parsed.database or not parsed.username:
        raise DevelopmentDatabaseSafetyError(
            f"{variable_name} must include host, database, and role"
        )
    routing_keys = _ROUTING_QUERY_KEYS.intersection(parsed.query)
    if routing_keys:
        raise DevelopmentDatabaseSafetyError(
            f"{variable_name} cannot route through query parameter(s): "
            + ", ".join(sorted(routing_keys))
        )
    return parsed, (
        parsed.host.casefold(),
        parsed.port or 5432,
        unquote(parsed.database),
        unquote(parsed.username),
    )


def _upload_path(value: str | None) -> Path | None:
    if not value:
        return None
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = BACKEND_ROOT / candidate
    if candidate.is_symlink():
        raise DevelopmentDatabaseSafetyError(
            "UPLOAD_STORAGE_DIR must not be a symlink during rebuild"
        )
    return candidate.resolve()


def _validate_upload_path(value: str | None) -> Path | None:
    resolved = _upload_path(value)
    if resolved is None:
        return None
    allowed = {
        (BACKEND_ROOT / "storage" / "uploads").resolve(),
        Path("/app/storage/uploads"),
    }
    if resolved not in allowed:
        raise DevelopmentDatabaseSafetyError(
            "UPLOAD_STORAGE_DIR is not a known local development upload path"
        )
    return resolved


def _clear_uploads(upload_path: Path | None) -> None:
    if upload_path is None:
        print(
            "UPLOAD_STORAGE_DIR is unset; database rebuild may leave unreferenced "
            "local uploads."
        )
        return
    upload_path.mkdir(parents=True, exist_ok=True)
    for entry in upload_path.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _admin_dsn(config: DevelopmentDatabaseConfig) -> str:
    parsed = make_url(config.migration_database_url).set(database="postgres")
    return parsed.set(drivername="postgresql").render_as_string(hide_password=False)


def _dispose_loaded_application_engine() -> None:
    module = sys.modules.get("app.db.database")
    engine = getattr(module, "engine", None)
    if engine is not None:
        engine.dispose()


@contextmanager
def _without_libpq_routing_environment():
    saved = {
        name: os.environ[name]
        for name in _LIBPQ_ROUTING_ENVIRONMENT
        if name in os.environ
    }
    for name in _LIBPQ_ROUTING_ENVIRONMENT:
        os.environ.pop(name, None)
    try:
        yield
    finally:
        for name in _LIBPQ_ROUTING_ENVIRONMENT:
            os.environ.pop(name, None)
        os.environ.update(saved)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the guarded development database command-line interface."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "rebuild"))
    args = parser.parse_args(argv)
    try:
        config, profile = validate_development_database_environment()
        print(
            "Validated disposable development database: "
            f"host={config.target.host} port={config.target.port} "
            f"database={config.target.database}"
        )
        if args.action == "rebuild":
            rebuild_development_database(config, profile)
            print(f"Rebuilt development database with profile={profile}")
        return 0
    except (DevelopmentDatabaseSafetyError, subprocess.CalledProcessError) as exc:
        print(f"Refusing development database rebuild: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
