"""Safety checks and lifecycle helpers for disposable PostgreSQL test databases."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from collections.abc import Generator, Iterable, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from app.db.routing_guard import (
    LIBPQ_ROUTING_ENVIRONMENT,
    ROUTING_QUERY_KEYS,
    without_libpq_routing_environment,
)

_ALLOWED_DATABASE_NAME = re.compile(r"^(test|fermplot_test)(?:_[a-z0-9]+)*$")
_PYTEST_WORKER_ID = re.compile(r"^gw[0-9]+$")
_MAX_POSTGRES_IDENTIFIER_LENGTH = 63
_SYSTEM_DATABASE_NAMES = frozenset({"fermplot", "postgres", "template0", "template1"})
_CONFIGURED_NON_TEST_URLS = (
    "DEVELOPMENT_DATABASE_URL",
    "DEMO_DATABASE_URL",
)


class TestDatabaseSafetyError(RuntimeError):
    """Raised before an unsafe or ambiguous test database operation can run."""


@dataclass(frozen=True)
class DatabaseTarget:
    """Connection-independent identity for a PostgreSQL database target."""

    host: str
    port: int
    database: str


@dataclass(frozen=True)
class TestDatabaseConfig:
    """Validated application and migration URLs for one disposable database."""

    database_url: str
    migration_database_url: str
    target: DatabaseTarget

    def for_sibling_database(self, database_name: str) -> TestDatabaseConfig:
        """Return validated URLs for a sibling disposable database."""
        _validate_disposable_database_name("derived database", database_name)
        database_url = _replace_database_name(self.database_url, database_name)
        migration_database_url = _replace_database_name(self.migration_database_url, database_name)
        return TestDatabaseConfig(
            database_url=database_url,
            migration_database_url=migration_database_url,
            target=DatabaseTarget(
                host=self.target.host,
                port=self.target.port,
                database=database_name,
            ),
        )

    def child_environment(self, environ: Mapping[str, str] | None = None) -> dict[str, str]:
        """Return an environment that cannot inherit a non-test runtime DSN."""
        child = dict(os.environ if environ is None else environ)
        for variable_name in LIBPQ_ROUTING_ENVIRONMENT:
            child.pop(variable_name, None)
        child["TEST_DATABASE_URL"] = self.database_url
        child["TEST_MIGRATION_DATABASE_URL"] = self.migration_database_url
        child["DATABASE_URL"] = self.database_url
        child["MIGRATION_DATABASE_URL"] = self.migration_database_url
        return child


def validate_test_database_environment(
    environ: Mapping[str, str] | None = None,
) -> TestDatabaseConfig:
    """Validate explicit test URLs without opening a network connection."""
    values = os.environ if environ is None else environ
    database_url = _required(values, "TEST_DATABASE_URL")
    migration_database_url = _required(values, "TEST_MIGRATION_DATABASE_URL")

    app_url, app_target = _parse_test_url("TEST_DATABASE_URL", database_url)
    migration_url, migration_target = _parse_test_url(
        "TEST_MIGRATION_DATABASE_URL", migration_database_url
    )
    if app_target != migration_target:
        raise TestDatabaseSafetyError(
            "TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must target "
            "the same host, port, and database"
        )

    for variable_name in _CONFIGURED_NON_TEST_URLS:
        configured = values.get(variable_name)
        if (
            configured not in (None, "")
            and _parse_target(variable_name, configured)[1] == app_target
        ):
            raise TestDatabaseSafetyError(f"{variable_name} targets the requested test database")

    if app_url.username in (None, "") or migration_url.username in (None, ""):
        raise TestDatabaseSafetyError("Test database URLs must include a role name")

    return TestDatabaseConfig(
        database_url=database_url,
        migration_database_url=migration_database_url,
        target=app_target,
    )


def derive_worker_database_configs(
    config: TestDatabaseConfig,
    worker_id: str | None,
) -> tuple[TestDatabaseConfig, TestDatabaseConfig]:
    """Return the working and template configs for one pytest process."""
    normalized_worker = "master" if worker_id is None else worker_id
    if normalized_worker == "master":
        working_name = config.target.database
    elif _PYTEST_WORKER_ID.fullmatch(normalized_worker):
        working_name = f"{config.target.database}_{normalized_worker}"
    else:
        raise TestDatabaseSafetyError(
            "PYTEST_XDIST_WORKER must be absent, 'master', or match ^gw[0-9]+$"
        )
    working = config.for_sibling_database(working_name)
    template = config.for_sibling_database(f"{working_name}_template")
    return working, template


def validate_test_upload_storage_path(value: str) -> Path:
    """Validate a runner-owned temporary upload directory."""
    candidate = Path(value)
    if not candidate.is_absolute():
        raise TestDatabaseSafetyError("FERMPLOT_TEST_UPLOAD_STORAGE_DIR must be an absolute path")
    resolved = candidate.resolve()
    temporary_root = Path(tempfile.gettempdir()).resolve()
    if (
        resolved.parent != temporary_root
        or not resolved.name.startswith("fermplot-acceptance-uploads-")
        or candidate.is_symlink()
    ):
        raise TestDatabaseSafetyError(
            "FERMPLOT_TEST_UPLOAD_STORAGE_DIR must be a non-symlinked "
            "fermplot-acceptance-uploads-* directory under the system temp root"
        )
    return resolved


def create_test_database(config: TestDatabaseConfig) -> bool:
    """Create the validated database, returning whether a database was created."""
    with without_libpq_routing_environment():
        with psycopg.connect(_admin_dsn(config), autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM pg_database WHERE datname = %s",
                    (config.target.database,),
                )
                if cursor.fetchone() is not None:
                    return False
                cursor.execute(
                    sql.SQL("CREATE DATABASE {}").format(sql.Identifier(config.target.database))
                )
    return True


def reset_test_database(config: TestDatabaseConfig) -> None:
    """Drop and recreate only the validated disposable test database."""
    with without_libpq_routing_environment():
        with psycopg.connect(_admin_dsn(config), autocommit=True) as connection:
            with connection.cursor() as cursor:
                _terminate_connections(cursor, config.target.database)
                cursor.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {}").format(
                        sql.Identifier(config.target.database)
                    )
                )
                cursor.execute(
                    sql.SQL("CREATE DATABASE {}").format(sql.Identifier(config.target.database))
                )


def rebuild_template_database(config: TestDatabaseConfig) -> None:
    """Drop and recreate one validated worker-private template database."""
    reset_test_database(config)


def copy_test_database(*, target: TestDatabaseConfig, source: TestDatabaseConfig) -> None:
    """Replace ``target`` with an exact copy of ``source``.

    One name must extend the other with an underscore suffix that does not start with a
    worker id, so a copy only moves between a database and its own template or
    snapshots, never between the base database and a worker's.
    """
    _require_sibling_targets(target, source)
    shorter, longer = sorted((target.target.database, source.target.database), key=len)
    suffix = longer.removeprefix(f"{shorter}_")
    if suffix == longer or _PYTEST_WORKER_ID.fullmatch(suffix.split("_", 1)[0]):
        raise TestDatabaseSafetyError("Copied database names must extend the working database")
    with without_libpq_routing_environment():
        with psycopg.connect(_admin_dsn(target), autocommit=True) as connection:
            with connection.cursor() as cursor:
                _terminate_connections(cursor, target.target.database)
                _terminate_connections(cursor, source.target.database)
                cursor.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {}").format(
                        sql.Identifier(target.target.database)
                    )
                )
                cursor.execute(
                    sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                        sql.Identifier(target.target.database),
                        sql.Identifier(source.target.database),
                    )
                )


def sibling_database_names(
    config: TestDatabaseConfig,
    existing_names: Iterable[str],
) -> tuple[str, ...]:
    """Return the disposable siblings of the validated base, never the base itself.

    A sibling is a database the runner derives from this base: the master
    template from ``derive_worker_database_configs``, a worker database, or any
    database a test derived from a worker database through
    ``for_sibling_database`` (``_template``, ``_stale``, ``_forward``, and the
    other per-test suffixes). Names outside that set — another base such as
    ``fermplot_test_other_gw0``, and anything failing the name guard — are never
    returned.
    """
    base = config.target.database
    _, master_template = derive_worker_database_configs(config, None)
    template_name = master_template.target.database
    siblings = []
    for name in sorted(set(existing_names)):
        if name == base or not _is_disposable_database_name(name):
            continue
        if name == template_name or _is_worker_sibling_name(config, name):
            siblings.append(name)
    return tuple(siblings)


def list_disposable_databases(
    config: TestDatabaseConfig,
) -> tuple[tuple[str, str], ...]:
    """Return every guard-passing disposable database with its printable size."""
    with without_libpq_routing_environment():
        with psycopg.connect(_admin_dsn(config), autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT datname, pg_size_pretty(pg_database_size(oid))
                    FROM pg_database
                    WHERE datallowconn AND NOT datistemplate
                    ORDER BY datname
                    """
                )
                rows = cursor.fetchall()
    return tuple((name, size) for name, size in rows if _is_disposable_database_name(name))


def drop_disposable_databases(
    config: TestDatabaseConfig,
    database_names: Sequence[str],
) -> None:
    """Terminate connections and drop each named disposable database."""
    targets = [config.for_sibling_database(name).target.database for name in database_names]
    if not targets:
        return
    with without_libpq_routing_environment():
        with psycopg.connect(_admin_dsn(config), autocommit=True) as connection:
            with connection.cursor() as cursor:
                for database_name in targets:
                    _terminate_connections(cursor, database_name)
                    cursor.execute(
                        sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database_name))
                    )


def prune_sibling_databases(
    config: TestDatabaseConfig,
) -> tuple[tuple[str, str], ...]:
    """Drop the base's disposable siblings, keeping the base, and report them.

    The base survives because ``make test-db-reset`` already owns it; only the
    siblings the runner leaves behind have no other exit path.
    """
    listed = list_disposable_databases(config)
    sizes = dict(listed)
    names = sibling_database_names(config, sizes)
    drop_disposable_databases(config, names)
    return tuple((name, sizes[name]) for name in names)


@contextmanager
def own_test_database(config: TestDatabaseConfig) -> Generator[psycopg.Connection[TupleRow]]:
    """Hold the base's server-side ownership until its run and cleanup finish."""
    owner_key = "FERMPLOT_TEST_DATABASE_OWNER"
    inherited = os.environ.get(owner_key)
    database = re.split(r"_gw[0-9]+(?:_|$)", config.target.database, maxsplit=1)[0]
    database = database.removesuffix("_template")
    target = [config.target.host, config.target.port, database]
    with without_libpq_routing_environment():
        connection = psycopg.connect(_admin_dsn(config), autocommit=True)
    with connection:
        inherited_target, pid, started = (
            json.loads(inherited) if inherited not in (None, "") else (None, None, None)
        )
        if inherited_target == target:
            ((acquired,),) = connection.execute(
                "SELECT pg_try_advisory_lock_shared(1179669587, hashtext(%s))",
                (database,),
            ).fetchall()
            ((held,),) = connection.execute(
                "SELECT EXISTS (SELECT FROM pg_locks JOIN pg_stat_activity USING (pid)"
                " WHERE locktype = 'advisory' AND backend_start = %s::timestamptz"
                " AND pid = %s AND classid = 1179669587"
                " AND objid = (hashtext(%s)::bigint & 4294967295) AND granted)",
                (started, pid, database),
            ).fetchall()
            if not acquired or not held:
                raise TestDatabaseSafetyError("Inherited database ownership has expired")
        else:
            ((acquired,),) = connection.execute(
                "SELECT pg_try_advisory_lock(1179669587, hashtext(%s))",
                (database,),
            ).fetchall()
            if not acquired:
                raise TestDatabaseSafetyError(
                    f"Disposable database {config.target.database!r} already has an active run"
                )
            # Descendants retain shared leases if this admitting process dies.
            connection.execute(
                "SELECT pg_advisory_lock_shared(1179669587, hashtext(%s))",
                (database,),
            )
            connection.execute("SELECT pg_advisory_unlock(1179669587, hashtext(%s))", (database,))
        ((started,),) = connection.execute(
            "SELECT backend_start FROM pg_stat_activity WHERE pid = pg_backend_pid()"
        ).fetchall()
        os.environ[owner_key] = json.dumps(
            [target, connection.info.backend_pid, started.isoformat()]
        )
        try:
            yield connection
        finally:
            if inherited is None:
                os.environ.pop(owner_key, None)
            else:
                os.environ[owner_key] = inherited


def run_guarded(
    command: Sequence[str],
    config: TestDatabaseConfig,
    *,
    environ: Mapping[str, str] | None = None,
    reset: bool = False,
    cwd: Path | None = None,
) -> int:
    """Own a validated target while resetting and running its child process."""
    if not command:
        raise TestDatabaseSafetyError("A command is required after --")
    with own_test_database(config) as ownership:
        if reset:
            reset_test_database(config)
        child = config.child_environment(environ)
        child["FERMPLOT_TEST_DATABASE_OWNER"] = os.environ["FERMPLOT_TEST_DATABASE_OWNER"]
        # A killed guard must leave its lease alive until the direct child exits.
        returncode = run_forwarding_signals(
            command, env=child, cwd=cwd, pass_fds=(ownership.fileno(),)
        )
        if reset and returncode == 0:
            prune_sibling_databases(config)
        return returncode


def run_forwarding_signals(
    command: Sequence[str],
    *,
    translate: Mapping[int, int] | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    pass_fds: Sequence[int] = (),
    start_new_session: bool = False,
) -> int:
    """Run a child and pass it the first SIGINT or SIGTERM, then wait for it to exit."""
    received: list[int] = []
    delivered = False
    process: subprocess.Popen[bytes] | None = None

    def deliver() -> None:
        nonlocal delivered
        if process is not None and received and not delivered:
            delivered = True
            process.send_signal(received[0])

    def forward(signum: int, _frame: object) -> None:
        if not received:
            received.append((translate or {}).get(signum, signum))
        deliver()

    previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        child = subprocess.Popen(
            list(command),
            env=env,
            cwd=cwd,
            pass_fds=pass_fds,
            start_new_session=start_new_session,
        )
        process = child
        deliver()
        return child.wait()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def apply_test_database_environment(
    environ: MutableMapping[str, str] | None = None,
) -> TestDatabaseConfig:
    """Validate and install test URLs as the active process URLs."""
    target = os.environ if environ is None else environ
    config = validate_test_database_environment(target)
    target.update(config.child_environment(target))
    return config


def _required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name)
    if value in (None, ""):
        raise TestDatabaseSafetyError(
            f"{name} is required; ambient DATABASE_URL values are never used"
        )
    return value


def _parse_test_url(variable_name: str, value: str) -> tuple[URL, DatabaseTarget]:
    parsed, target = _parse_target(variable_name, value)
    _validate_disposable_database_name(variable_name, target.database)
    return parsed, target


def _validate_disposable_database_name(variable_name: str, database: str) -> None:
    if database in _SYSTEM_DATABASE_NAMES:
        raise TestDatabaseSafetyError(
            f"{variable_name} cannot target protected database {database!r}"
        )
    if len(
        database.encode("utf-8")
    ) > _MAX_POSTGRES_IDENTIFIER_LENGTH or not _ALLOWED_DATABASE_NAME.fullmatch(database):
        raise TestDatabaseSafetyError(
            f"{variable_name} database must be a PostgreSQL-safe disposable name "
            "beginning with test or fermplot_test"
        )


def _is_disposable_database_name(database: str) -> bool:
    try:
        _validate_disposable_database_name("candidate database", database)
    except TestDatabaseSafetyError:
        return False
    return True


def _is_worker_sibling_name(config: TestDatabaseConfig, name: str) -> bool:
    prefix = f"{config.target.database}_"
    if not name.startswith(prefix):
        return False
    worker_id = name[len(prefix) :].split("_", 1)[0]
    if not _PYTEST_WORKER_ID.fullmatch(worker_id):
        return False
    working, _ = derive_worker_database_configs(config, worker_id)
    working_name = working.target.database
    return name == working_name or name.startswith(f"{working_name}_")


def _parse_target(variable_name: str, value: str) -> tuple[URL, DatabaseTarget]:
    try:
        parsed = make_url(value)
    except ArgumentError as exc:
        raise TestDatabaseSafetyError(f"{variable_name} must be a valid PostgreSQL URL") from exc

    if not (
        parsed.drivername == "postgres"
        or parsed.drivername == "postgresql"
        or parsed.drivername.startswith("postgresql+")
    ):
        raise TestDatabaseSafetyError(f"{variable_name} must use a PostgreSQL driver")
    if parsed.host is None:
        raise TestDatabaseSafetyError(f"{variable_name} must include a host")
    if parsed.database in (None, ""):
        raise TestDatabaseSafetyError(f"{variable_name} must include a database name")

    routing_keys = ROUTING_QUERY_KEYS.intersection(parsed.query)
    if routing_keys:
        names = ", ".join(sorted(routing_keys))
        raise TestDatabaseSafetyError(
            f"{variable_name} cannot route through query parameter(s): {names}"
        )

    database = unquote(parsed.database)
    return parsed, DatabaseTarget(
        host=parsed.host.casefold(),
        port=parsed.port or 5432,
        database=database,
    )


def _admin_dsn(config: TestDatabaseConfig) -> str:
    parsed = make_url(config.migration_database_url).set(database="postgres")
    driver = "postgresql" if parsed.drivername.startswith("postgres") else parsed.drivername
    return parsed.set(drivername=driver).render_as_string(hide_password=False)


def _replace_database_name(value: str, database_name: str) -> str:
    parsed = make_url(value).set(database=database_name)
    return parsed.render_as_string(hide_password=False)


def _require_sibling_targets(
    working: TestDatabaseConfig,
    template: TestDatabaseConfig,
) -> None:
    if working.target.host != template.target.host or working.target.port != template.target.port:
        raise TestDatabaseSafetyError("Working and template databases must share a host and port")


def _terminate_connections(cursor: psycopg.Cursor[TupleRow], database_name: str) -> None:
    cursor.execute(
        """
        SELECT pg_terminate_backend(pid)
        FROM pg_stat_activity
        WHERE datname = %s AND pid <> pg_backend_pid()
        """,
        (database_name,),
    )


def _run_prune(
    config: TestDatabaseConfig,
    all_test_databases: bool,
    confirmed: bool,
) -> int:
    if all_test_databases:
        listed = list_disposable_databases(config)
        _print_databases("Disposable test databases", listed)
        if not confirmed:
            print(
                f"Listed {len(listed)} disposable test database(s); "
                "nothing dropped. Pass --yes to drop them."
            )
            return 0
        drop_disposable_databases(config, [name for name, _ in listed])
        print(f"Dropped {len(listed)} disposable test database(s).")
        return 0
    dropped = prune_sibling_databases(config)
    _print_databases(f"Disposable siblings of {config.target.database}", dropped)
    print(
        f"Dropped {len(dropped)} disposable sibling database(s); "
        f"kept the base {config.target.database}."
    )
    return 0


def _print_databases(heading: str, databases: Sequence[tuple[str, str]]) -> None:
    print(f"{heading}:")
    for name, size in databases:
        print(f"  {name} {size}")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the guarded test-database command-line interface."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("check", help="validate and print the target name")
    subparsers.add_parser("create", help="create the test database if absent")
    subparsers.add_parser("reset", help="drop and recreate the test database")
    prune_parser = subparsers.add_parser(
        "prune", help="drop the disposable siblings of the test database"
    )
    prune_parser.add_argument(
        "--all-test-databases",
        action="store_true",
        help="act on every disposable test database, not only this base's siblings",
    )
    prune_parser.add_argument(
        "--yes",
        action="store_true",
        help="required to drop with --all-test-databases, which lists by default",
    )
    run_parser = subparsers.add_parser("run", help="run a command with guarded URLs")
    run_parser.add_argument("--reset", action="store_true", help="reset after taking ownership")
    run_parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    try:
        config = validate_test_database_environment()
        if args.action == "check":
            print(f"Validated disposable test database: {config.target.database}")
            return 0
        if args.action == "create":
            with own_test_database(config):
                created = create_test_database(config)
            print(
                f"{'Created' if created else 'Found'} disposable test database: "
                f"{config.target.database}"
            )
            return 0
        if args.action == "reset":
            with own_test_database(config):
                reset_test_database(config)
            print(f"Reset disposable test database: {config.target.database}")
            return 0
        if args.action == "prune":
            if args.all_test_databases:
                return _run_prune(config, True, args.yes)
            with own_test_database(config):
                return _run_prune(config, False, args.yes)
        command = args.command
        if command[:1] == ["--"]:
            command = command[1:]
        return run_guarded(command, config, reset=args.reset)
    except TestDatabaseSafetyError as exc:
        print(f"Refusing unsafe test database operation: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
