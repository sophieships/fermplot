"""Restore one retained bundle into a newly created guarded test database and fresh root."""

import argparse
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from app.db.test_database import (
    TestDatabaseConfig,
    create_test_database,
    validate_test_database_environment,
)
from app.db.transaction_budget import transaction_budget
from app.services.retained_backup import DUMP_NAME, read_bundle_manifest
from app.services.retained_restore import (
    RetainedRestoreError,
    bind_destination_capacity,
    derive_restore_list,
    list_command,
    restore_command,
    restore_files,
    verify_file_closure,
    verify_restored_database,
)
from app.services.retained_storage import retained_file_exclusion

DOCKER_BUNDLE_MOUNT = "/bundle"
DOCKER_LIST_MOUNT = "/restore-list"


def database_address(url: URL) -> str:
    """Host, port and database of a DSN without credentials."""
    return f"{url.host}:{url.port}/{url.database}"


def docker_restore_client(
    *, image: str, network: str, bundle: Path, list_dir: Path, database_url: URL, container_url: URL
) -> tuple[tuple[str, ...], URL, str, str]:
    """Run ``pg_restore`` from the matching image against the same intended database.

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
        f"{bundle}:{DOCKER_BUNDLE_MOUNT}:ro",
        "-v",
        f"{list_dir}:{DOCKER_LIST_MOUNT}",
        image,
        "pg_restore",
    )
    return (
        client,
        container_url.set(password=database_url.password),
        f"{DOCKER_BUNDLE_MOUNT}/{DUMP_NAME}",
        f"{DOCKER_LIST_MOUNT}/restore.list",
    )


def _run(command: list[str], *, password: str, capture: bool = False) -> str:
    completed = subprocess.run(
        command,
        env={**os.environ, "PGPASSWORD": password},
        check=False,
        capture_output=capture,
        text=capture,
    )
    if completed.returncode != 0:
        raise RetainedRestoreError(f"pg_restore exited with code {completed.returncode}")
    return completed.stdout if capture else ""


def _fresh_destination_root(path: Path, source_root: str) -> Path:
    root = path.absolute()
    if str(root) == source_root:
        raise RetainedRestoreError("destination root is the bundle's source root")
    if root.exists() and any(root.iterdir()):
        raise RetainedRestoreError("destination root must be a new or empty directory")
    root.mkdir(parents=True, exist_ok=True)
    return root


def restore_bundle(
    config: TestDatabaseConfig,
    *,
    bundle: Path,
    destination_root: Path,
    actor: str,
    reason: str,
    docker: tuple[str, str, str] | None,
) -> dict:
    """Create the guarded target, restore the reviewed TOC, copy files and bind the device."""
    started = datetime.now(timezone.utc)
    manifest = read_bundle_manifest(bundle)
    owner_url = make_url(config.migration_database_url)
    if owner_url.password is None:
        raise RetainedRestoreError("TEST_MIGRATION_DATABASE_URL must carry the role password")
    destination_address = database_address(owner_url)
    if destination_address == manifest["source_address"]:
        raise RetainedRestoreError("destination database is the bundle's source database")
    root = _fresh_destination_root(destination_root, manifest["storage_root"])
    if not create_test_database(config):
        raise RetainedRestoreError(
            f"database {config.target.database} already exists; restore only into a new target"
        )
    with tempfile.TemporaryDirectory(prefix=".retained-restore-") as list_dir:
        if docker is None:
            client, restore_url = ("pg_restore",), owner_url
            dump_path, list_path = str(bundle / DUMP_NAME), str(Path(list_dir) / "restore.list")
        else:
            image, network, container_dbname = docker
            client, restore_url, dump_path, list_path = docker_restore_client(
                image=image,
                network=network,
                bundle=bundle,
                list_dir=Path(list_dir),
                database_url=owner_url,
                container_url=make_url(container_dbname),
            )
        listing = _run(
            list_command(dump_path, client=client), password=owner_url.password, capture=True
        )
        Path(list_dir, "restore.list").write_text(derive_restore_list(listing), encoding="utf-8")
        _run(
            restore_command(restore_url, dump_path=dump_path, list_path=list_path, client=client),
            password=owner_url.password,
        )
    engine = create_engine(config.migration_database_url)
    try:
        with retained_file_exclusion(root, whole_volume=True):
            copied = restore_files(bundle, root)
            with engine.connect() as connection:
                with Session(bind=connection, autoflush=False) as db:
                    with transaction_budget(
                        db.connection(), timeout_ms=600_000, lock_timeout_ms=250
                    ):
                        restored = verify_restored_database(db, manifest)
                        verify_file_closure(db, root)
                        provenance = bind_destination_capacity(
                            db,
                            manifest=manifest,
                            destination_root=root,
                            destination_address=destination_address,
                            actor=actor,
                            reason=reason,
                        )
                        db.commit()
    finally:
        engine.dispose()
    return {
        "schema_version": 1,
        "started_at": started.isoformat(),
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "bundle_digest": manifest["bundle_digest"],
        "backup_id": manifest["backup_id"],
        "source_address": manifest["source_address"],
        "destination_address": destination_address,
        "destination_root": str(root),
        "restored": {key: restored[key] for key in ("schema_revision", "counts", "reservations")},
        "files": {"count": len(copied), "bytes": sum(item.bytes for item in copied)},
        "capacity_binding": provenance,
    }


def main() -> int:
    """Restore only into the validated disposable test database named by the test DSNs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--destination-root", type=Path, required=True)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--report", type=Path, help="New file receiving the restore report")
    parser.add_argument("--docker-image")
    parser.add_argument("--docker-network")
    parser.add_argument("--docker-dbname")
    args = parser.parse_args()
    docker_options = (args.docker_image, args.docker_network, args.docker_dbname)
    if any(docker_options) and not all(docker_options):
        parser.error("--docker-image, --docker-network and --docker-dbname go together")
    if not args.actor.strip() or not args.reason.strip():
        parser.error("--actor and --reason must not be blank")
    if args.report is not None and args.report.exists():
        parser.error("--report must name a new file")
    config = validate_test_database_environment()
    report = restore_bundle(
        config,
        bundle=args.bundle.absolute(),
        destination_root=args.destination_root,
        actor=args.actor,
        reason=args.reason,
        docker=docker_options if args.docker_image else None,
    )
    payload = json.dumps(report, indent=2, sort_keys=True)
    if args.report is not None:
        with os.fdopen(
            os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
        ) as handle:
            handle.write(payload)
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
