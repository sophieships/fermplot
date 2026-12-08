"""Bundle one database snapshot with every retained file it references."""

import argparse
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.db.client_dsn import OperatorDatabaseError, client_dbname
from app.db.engines import create_utc_engine
from app.db.retained_client import MAX_WINDOW_SECONDS, request_client
from app.db.transaction_budget import transaction_budget
from app.services.retained_backup import (
    DUMP_NAME,
    FILES_NAME,
    RetainedBackupError,
    admit_bundle_scope,
    copy_required_files,
    dump_command,
    enumerate_required_files,
    export_snapshot,
    publish_bundle,
    snapshot_context,
    write_file_inventory,
)
from app.services.retained_storage import retained_file_exclusion

DOCKER_BUNDLE_MOUNT = "/bundle"
TERMINATE_GRACE_SECONDS = 10
CONTAINER_STOP_SECONDS = 30


def deadline_checkpoint(deadline: float, error: type[Exception], code: str) -> Callable[[], None]:
    """A checkpoint that raises ``error(code)`` once the one operation deadline has passed."""

    def check() -> None:
        if monotonic() > deadline:
            raise error(code)

    return check


def docker_client(
    tool: str,
    *,
    image: str,
    network: str,
    container_name: str,
    mounts: tuple[tuple[Path, str], ...],
    database_url: URL,
    container_url: URL,
) -> tuple[tuple[str, ...], URL]:
    """Run a PostgreSQL client from the matching image against the same intended database.

    ``container_url`` is the operator's explicit translation of the database address as
    the container reaches it; it must name the same database and role as the operator DSN.
    The password travels through ``PGPASSWORD`` inherited from this process, never argv. The
    container is named so a timed-out run can be stopped, not merely abandoned.

    Raises:
        ValueError: The translated address names another database or role.
    """
    if (container_url.database, container_url.username) != (
        database_url.database,
        database_url.username,
    ):
        raise ValueError("the container database address must name the same database and role")
    client: list[str] = ["docker", "run", "--rm", "--name", container_name, "--network", network]
    client += ["-e", "PGPASSWORD"]
    for host_path, mount in mounts:
        client += ["-v", f"{host_path}:{mount}"]
    client += [image, tool]
    return tuple(client), container_url.set(password=database_url.password)


def stop_container(name: str) -> bool:
    """Stop and remove a runner-owned tool container; returns whether Docker confirmed it."""
    completed = subprocess.run(
        ["docker", "rm", "-f", name],
        check=False,
        capture_output=True,
        text=True,
        timeout=CONTAINER_STOP_SECONDS,
    )
    return completed.returncode == 0


def run_bounded(
    command: list[str],
    *,
    password: str,
    deadline: float,
    error: type[Exception],
    container_name: str | None = None,
    capture: bool = False,
) -> str:
    """Run a client tool until the deadline; on expiry terminate it and report the evidence.

    Raises:
        error: The tool failed, or the deadline passed and the process (and its container,
            when Docker owns it) was terminated; the message records what was observed.
    """
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise error("deadline passed before the client tool started")
    process = subprocess.Popen(
        command,
        env={**os.environ, "PGPASSWORD": password},
        stdout=subprocess.PIPE if capture else None,
        text=capture,
    )
    try:
        stdout, _ = process.communicate(timeout=remaining)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=TERMINATE_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        container = ""
        if container_name is not None:
            container = f", container {container_name} stopped={stop_container(container_name)}"
        raise error(
            f"deadline passed; {command[0]} pid {process.pid} terminated with "
            f"returncode {process.returncode}{container}"
        ) from None
    if process.returncode != 0:
        raise error(f"{command[0]} exited with code {process.returncode}")
    return stdout or ""


def main() -> int:
    """Take a whole-volume exclusion, export one snapshot, dump it and copy its file closure."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New private bundle directory")
    parser.add_argument(
        "--window-seconds",
        type=int,
        required=True,
        help="One wall-clock bound for the whole backup, including the dump",
    )
    parser.add_argument("--external-client", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--docker-image", help="PostgreSQL client image, e.g. postgres:16-alpine")
    parser.add_argument("--docker-network", help="Docker network that reaches the database")
    parser.add_argument(
        "--docker-dbname",
        help="The same database as MIGRATION_DATABASE_URL, addressed as the container reaches it",
    )
    args = parser.parse_args()
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if database_url in (None, ""):
        parser.error("MIGRATION_DATABASE_URL is required")
    storage_root = os.environ.get("UPLOAD_STORAGE_DIR")
    if storage_root in (None, "") or not Path(storage_root).is_absolute():
        parser.error("UPLOAD_STORAGE_DIR must be set to the absolute retained root")
    if not 0 < args.window_seconds <= MAX_WINDOW_SECONDS:
        parser.error(f"--window-seconds must be in 1..{MAX_WINDOW_SECONDS}")
    docker_options = (args.docker_image, args.docker_network, args.docker_dbname)
    if any(docker_options) and not all(docker_options):
        parser.error("--docker-image, --docker-network and --docker-dbname go together")
    if args.external_client and any(docker_options):
        parser.error("external client cannot be combined with Docker options")
    output = args.output.absolute()
    if output.exists():
        parser.error("Bundle output already exists; choose a new directory")
    parsed = make_url(database_url)
    if parsed.password is None:
        parser.error("MIGRATION_DATABASE_URL must carry the role password")
    try:
        client_dbname(parsed)
        if args.docker_dbname:
            client_dbname(make_url(args.docker_dbname))
    except OperatorDatabaseError as error:
        parser.error(str(error))
    root = Path(storage_root)
    started_at = utc_now()
    deadline = monotonic() + args.window_seconds
    backup_id = uuid4()
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.parent / f".{output.name}.staging-{backup_id}"
    staging.mkdir(mode=0o700)
    engine = create_utc_engine(database_url)
    try:
        manifest = _bundle(
            engine,
            args,
            parsed=parsed,
            root=root,
            staging=staging,
            output=output,
            backup_id=backup_id,
            started_at=started_at,
            deadline=deadline,
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        engine.dispose()


def _bundle(
    engine: Engine,
    args: argparse.Namespace,
    *,
    parsed: URL,
    root: Path,
    staging: Path,
    output: Path,
    backup_id: UUID,
    started_at: datetime,
    deadline: float,
) -> dict[str, object]:
    check = deadline_checkpoint(deadline, RetainedBackupError, "retained_backup_deadline")
    with retained_file_exclusion(root, whole_volume=True):
        with engine.connect() as connection:
            connection = connection.execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
            with Session(bind=connection, autoflush=False) as db:
                with transaction_budget(
                    db.connection(), timeout_ms=args.window_seconds * 1000, lock_timeout_ms=250
                ):
                    snapshot = export_snapshot(db)
                    admitted = admit_bundle_scope(db)
                    context = snapshot_context(db)
                    required = enumerate_required_files(db, storage_root=root, checkpoint=check)
                    unavailable: list[str] = []
                    inventory = write_file_inventory(
                        copy_required_files(
                            required.values(),
                            storage_root=root,
                            staging=staging,
                            unavailable=unavailable,
                            checkpoint=check,
                        ),
                        staging / FILES_NAME,
                        checkpoint=check,
                    )
                    if getattr(args, "external_client", False):
                        request_client(
                            "dump", directory=staging, deadline=deadline, snapshot=snapshot
                        )
                    else:
                        container_name = None
                        if args.docker_image:
                            container_name = f"fermplot-retained-dump-{backup_id}"
                            client, dump_url = docker_client(
                                "pg_dump",
                                image=args.docker_image,
                                network=args.docker_network,
                                container_name=container_name,
                                mounts=((staging, DOCKER_BUNDLE_MOUNT),),
                                database_url=parsed,
                                container_url=make_url(args.docker_dbname),
                            )
                            dump_path = f"{DOCKER_BUNDLE_MOUNT}/{DUMP_NAME}"
                        else:
                            client, dump_url, dump_path = (
                                ("pg_dump",),
                                parsed,
                                str(staging / DUMP_NAME),
                            )
                        command = dump_command(
                            dump_url, snapshot=snapshot, output=dump_path, client=client
                        )
                        run_bounded(
                            command,
                            password=cast(str, parsed.password),
                            deadline=deadline,
                            error=RetainedBackupError,
                            container_name=container_name,
                        )
                    return publish_bundle(
                        staging,
                        output,
                        backup_id=backup_id,
                        started_at=started_at,
                        window_seconds=args.window_seconds,
                        context=context,
                        admitted=admitted,
                        storage_root=root,
                        source_address=f"{parsed.host}:{parsed.port}/{parsed.database}",
                        exclusion_held=True,
                        inventory=inventory,
                        unavailable=unavailable,
                        checkpoint=check,
                    )


if __name__ == "__main__":
    raise SystemExit(main())
