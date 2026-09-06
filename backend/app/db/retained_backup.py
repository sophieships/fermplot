"""Bundle one database snapshot with every retained file it references."""

import argparse
import json
import os
import shlex
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from app.db.transaction_budget import transaction_budget
from app.services.retained_backup import (
    DUMP_NAME,
    FILES_NAME,
    RetainedBackupError,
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


def docker_dump_client(
    *, image: str, network: str, staging: Path, database_url: URL, container_url: URL
) -> tuple[tuple[str, ...], URL, str]:
    """Run ``pg_dump`` from the matching PostgreSQL image against the same intended database.

    ``container_url`` is the operator's explicit translation of the database address as
    the container reaches it; it must name the same database and role as the operator DSN.
    The password travels through ``PGPASSWORD`` inherited from this process, never argv.

    Raises:
        ValueError: The translated address names another database or role.
    """
    if (container_url.database, container_url.username) != (
        database_url.database,
        database_url.username,
    ):
        raise ValueError("the container database address must name the same database and role")
    client = (
        "docker",
        "run",
        "--rm",
        "--network",
        network,
        "-e",
        "PGPASSWORD",
        "-v",
        f"{staging}:{DOCKER_BUNDLE_MOUNT}",
        image,
        "pg_dump",
    )
    dump_url = container_url.set(password=database_url.password)
    return client, dump_url, f"{DOCKER_BUNDLE_MOUNT}/{DUMP_NAME}"


def run_dump(command: list[str], *, password: str) -> None:
    """Run the dump with the password in the child's environment only."""
    completed = subprocess.run(
        command, env={**os.environ, "PGPASSWORD": password}, check=False
    )
    if completed.returncode != 0:
        raise RetainedBackupError(f"pg_dump failed with exit code {completed.returncode}")


def main() -> int:
    """Take a whole-volume exclusion, export one snapshot, dump it and copy its file closure."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New private bundle directory")
    parser.add_argument("--docker-image", help="PostgreSQL client image, e.g. postgres:16-alpine")
    parser.add_argument("--docker-network", help="Docker network that reaches the database")
    parser.add_argument(
        "--docker-dbname",
        help="The same database as MIGRATION_DATABASE_URL, addressed as the container reaches it",
    )
    args = parser.parse_args()
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if not database_url:
        parser.error("MIGRATION_DATABASE_URL is required")
    storage_root = os.environ.get("UPLOAD_STORAGE_DIR")
    if not storage_root or not Path(storage_root).is_absolute():
        parser.error("UPLOAD_STORAGE_DIR must be set to the absolute retained root")
    docker_options = (args.docker_image, args.docker_network, args.docker_dbname)
    if any(docker_options) and not all(docker_options):
        parser.error("--docker-image, --docker-network and --docker-dbname go together")
    output = args.output.absolute()
    if output.exists():
        parser.error("Bundle output already exists; choose a new directory")
    parsed = make_url(database_url)
    if parsed.password is None:
        parser.error("MIGRATION_DATABASE_URL must carry the role password")
    root = Path(storage_root)
    started_at = datetime.now(timezone.utc)
    backup_id = uuid4()
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.parent / f".{output.name}.staging-{backup_id}"
    staging.mkdir(mode=0o700)
    engine = create_engine(database_url)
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
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        engine.dispose()


def _bundle(engine, args, *, parsed, root, staging, output, backup_id, started_at) -> dict:
    with retained_file_exclusion(root, whole_volume=True):
        with engine.connect() as connection:
            connection = connection.execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
            with Session(bind=connection, autoflush=False) as db:
                with transaction_budget(
                    db.connection(), timeout_ms=3_600_000, lock_timeout_ms=250
                ):
                    snapshot = export_snapshot(db)
                    context = snapshot_context(db)
                    required = enumerate_required_files(db, storage_root=root)
                    copied, unavailable = copy_required_files(
                        required.values(), storage_root=root, staging=staging
                    )
                    inventory_digest, lines = write_file_inventory(
                        copied, staging / FILES_NAME
                    )
                    if args.docker_image:
                        client, dump_url, dump_path = docker_dump_client(
                            image=args.docker_image,
                            network=args.docker_network,
                            staging=staging,
                            database_url=parsed,
                            container_url=make_url(args.docker_dbname),
                        )
                    else:
                        client, dump_url, dump_path = (
                            ("pg_dump",),
                            parsed,
                            str(staging / DUMP_NAME),
                        )
                    command = dump_command(
                        dump_url, snapshot=snapshot, output=dump_path, client=client
                    )
                    print(shlex.join(command))
                    run_dump(command, password=parsed.password)
                    return publish_bundle(
                        staging,
                        output,
                        backup_id=backup_id,
                        started_at=started_at,
                        context=context,
                        storage_root=root,
                        source_address=f"{parsed.host}:{parsed.port}/{parsed.database}",
                        exclusion_held=True,
                        copied=copied,
                        unavailable=unavailable,
                        inventory_digest=inventory_digest,
                        inventory_lines=lines,
                    )


if __name__ == "__main__":
    raise SystemExit(main())
