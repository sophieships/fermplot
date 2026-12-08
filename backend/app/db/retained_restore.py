"""Restore one retained bundle into a newly created guarded test database and fresh root."""

import argparse
import json
import os
import tempfile
from pathlib import Path
from time import monotonic

from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.digests import sha256_hex
from app.db._files import read_bounded_text, write_private_text
from app.db.client_dsn import OperatorDatabaseError, client_dbname
from app.db.engines import create_utc_engine
from app.db.retained_backup import (
    MAX_WINDOW_SECONDS,
    deadline_checkpoint,
    docker_client,
    run_bounded,
)
from app.db.retained_client import request_client
from app.db.test_database import (
    TestDatabaseConfig,
    create_test_database,
    validate_test_database_environment,
)
from app.db.transaction_budget import transaction_budget
from app.schemas.retained_storage_configuration import RestoreBindingPlan
from app.services.retained_backup import (
    DUMP_NAME,
    fsync_tree,
    read_bundle_manifest,
)
from app.services.retained_restore import (
    RetainedRestoreError,
    bind_destination_capacity,
    binding_template,
    check_binding_plan,
    derive_restore_list,
    list_command,
    measure_destination,
    restore_command,
    restore_files,
    source_capacity,
    verify_file_closure,
    verify_restored_database,
)
from app.services.retained_storage import fsync_directory, retained_file_exclusion
from app.services.retained_storage_operations import document_digest

DOCKER_BUNDLE_MOUNT = "/bundle"
DOCKER_LIST_MOUNT = "/restore-list"
DOCUMENT_BYTE_LIMIT = 1024 * 1024


def database_address(url: URL) -> str:
    """Host, port and database of a DSN without credentials."""
    return f"{url.host}:{url.port}/{url.database}"


def _read(path: Path) -> str:
    return read_bounded_text(
        path, byte_limit=DOCUMENT_BYTE_LIMIT, size_error="Binding plan exceeds 1 MiB"
    )


def fresh_destination_root(path: Path) -> Path:
    """Require a new or empty destination root and create it.

    The proposal mounts a different fresh volume at the same in-container path the source
    used, so the path text is not compared with the bundle's; emptiness, the newly created
    database and the recorded device provenance are the isolation safeguards.
    """
    root = path.absolute()
    if root.is_symlink():
        raise RetainedRestoreError("destination root must not be a symlink")
    if root.exists() and any(root.iterdir()):
        raise RetainedRestoreError("destination root must be a new or empty directory")
    root.mkdir(parents=True, exist_ok=True)
    return root


def write_destination_measurement(
    manifest: dict[str, object], *, destination_root: Path, destination_address: str, output: Path
) -> dict[str, str | int]:
    """Publish the destination measurement and binding template the operator reviews."""
    if output.exists():
        raise ValueError("Measurement output already exists; choose a new directory")
    measurement = measure_destination(
        manifest, destination_root=destination_root, destination_address=destination_address
    )
    if measurement is None:
        raise RetainedRestoreError("the bundle's source had no capacity row; nothing to bind")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".retained-restore-", dir=output.parent) as staging:
        write_private_text(
            Path(staging) / "destination-measurement.json",
            measurement.model_dump_json(indent=2),
        )
        write_private_text(
            Path(staging) / "binding-template.json",
            json.dumps(binding_template(measurement), indent=2, sort_keys=True),
        )
        os.rename(staging, output)
    return {
        "schema_version": 1,
        "measurement_digest": document_digest(measurement),
        "destination_root": measurement.volume.root,
        "destination_device": measurement.volume.device,
        "available_bytes": measurement.volume.available_bytes,
        "required_reserve_bytes": measurement.required_reserve_bytes,
        "output": str(output),
    }


def restore_bundle(
    config: TestDatabaseConfig,
    *,
    bundle: Path,
    destination_root: Path,
    binding: tuple[RestoreBindingPlan, str] | None,
    actor: str,
    reason: str,
    docker: tuple[str, str, str] | None,
    window_seconds: int,
    external_client: bool = False,
    client_directory: Path | None = None,
) -> dict[str, object]:
    """Create the guarded target, restore the reviewed TOC, copy files and bind the device.

    ``binding`` is the reviewed plan and its digest; it is required exactly when the source
    had a capacity row. The plan is checked against the bundle, destination and device
    before any database is created, and its headroom is measured again at the final binding.
    One deadline covers bundle verification, the client tools, file copy and the database
    work.
    """
    started = utc_now()
    deadline = monotonic() + window_seconds
    check = deadline_checkpoint(deadline, RetainedRestoreError, "retained_restore_deadline")
    manifest = read_bundle_manifest(bundle, checkpoint=check)
    owner_url = make_url(config.migration_database_url)
    if owner_url.password is None:
        raise RetainedRestoreError("TEST_MIGRATION_DATABASE_URL must carry the role password")
    destination_address = database_address(owner_url)
    if destination_address == manifest["source_address"]:
        raise RetainedRestoreError("destination database is the bundle's source database")
    root = fresh_destination_root(destination_root)
    if (source_capacity(manifest) is None) != (binding is None):
        raise RetainedRestoreError(
            "a binding plan is required exactly when the bundle's source had a capacity row"
        )
    if binding is not None:
        check_binding_plan(
            binding[0],
            expected_digest=binding[1],
            manifest=manifest,
            destination_root=root,
            destination_address=destination_address,
        )
    if not create_test_database(config):
        raise RetainedRestoreError(
            f"database {config.target.database} already exists; restore only into a new target"
        )
    if external_client:
        if docker is not None or client_directory is None:
            raise RetainedRestoreError("external restore requires its private client directory")
        client_directory.mkdir(mode=0o700)
        (client_directory / "bundle-key").write_text(str(bundle), encoding="utf-8")
        request_client("list", directory=client_directory, deadline=deadline)
        listing = (client_directory / "archive.list").read_text(encoding="utf-8")
        derived = derive_restore_list(listing).encode("utf-8")
        (client_directory / "restore.list").write_bytes(derived)
        request_client("restore", directory=client_directory, deadline=deadline)
    else:
        with tempfile.TemporaryDirectory(prefix=".retained-restore-") as list_dir:
            container_name = None
            if docker is None:
                client, restore_url = ("pg_restore",), owner_url
                dump_path, list_path = str(bundle / DUMP_NAME), str(Path(list_dir) / "restore.list")
            else:
                image, network, container_dbname = docker
                container_name = f"fermplot-retained-restore-{manifest['backup_id']}"
                client, restore_url = docker_client(
                    "pg_restore",
                    image=image,
                    network=network,
                    container_name=container_name,
                    mounts=(
                        (bundle, f"{DOCKER_BUNDLE_MOUNT}:ro"),
                        (Path(list_dir), DOCKER_LIST_MOUNT),
                    ),
                    database_url=owner_url,
                    container_url=make_url(container_dbname),
                )
                dump_path = f"{DOCKER_BUNDLE_MOUNT}/{DUMP_NAME}"
                list_path = f"{DOCKER_LIST_MOUNT}/restore.list"
            listing = run_bounded(
                list_command(dump_path, client=client),
                password=owner_url.password,
                deadline=deadline,
                error=RetainedRestoreError,
                container_name=container_name,
                capture=True,
            )
            derived = derive_restore_list(listing).encode("utf-8")
            Path(list_dir, "restore.list").write_bytes(derived)
            run_bounded(
                restore_command(
                    restore_url, dump_path=dump_path, list_path=list_path, client=client
                ),
                password=owner_url.password,
                deadline=deadline,
                error=RetainedRestoreError,
                container_name=container_name,
            )
    engine = create_utc_engine(config.migration_database_url)
    try:
        with retained_file_exclusion(root, whole_volume=True):
            count, total = restore_files(
                bundle, root, expected_count=manifest["files"]["count"], checkpoint=check
            )
            fsync_tree(root, checkpoint=check)
            fsync_directory(root.parent)
            check()
            with engine.connect() as connection:
                with Session(bind=connection, autoflush=False) as db:
                    with transaction_budget(
                        db.connection(),
                        timeout_ms=max(1, int((deadline - monotonic()) * 1000)),
                        lock_timeout_ms=250,
                    ):
                        restored = verify_restored_database(db, manifest)
                        verify_file_closure(db, root, checkpoint=check)
                        provenance = None
                        if binding is not None:
                            plan, expected_digest = binding
                            provenance = bind_destination_capacity(
                                db,
                                plan=plan,
                                expected_digest=expected_digest,
                                manifest=manifest,
                                destination_root=root,
                                destination_address=destination_address,
                                actor=actor,
                                reason=reason,
                                restore_toc_digest=sha256_hex(derived),
                            )
                        check()
                        db.commit()
    finally:
        engine.dispose()
    return {
        "schema_version": 1,
        "started_at": started.isoformat(),
        "completed_at": utc_now().isoformat(),
        "window_seconds": window_seconds,
        "bundle_digest": manifest["bundle_digest"],
        "backup_id": manifest["backup_id"],
        "restore_toc_digest": sha256_hex(derived),
        "source_address": manifest["source_address"],
        "destination_address": destination_address,
        "destination_root": str(root),
        "same_mount_path": str(root) == manifest["storage_root"],
        "restored": {key: restored[key] for key in ("schema_revision", "counts", "reservations")},
        "files": {"count": count, "bytes": total},
        "capacity_binding": provenance,
    }


def main() -> int:
    """Restore only into the validated disposable test database named by the test DSNs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--destination-root", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--measure-destination",
        action="store_true",
        help="Only measure the empty destination and write a binding template",
    )
    mode.add_argument("--binding", type=Path, help="The reviewed destination binding plan")
    parser.add_argument("--output", type=Path, help="New directory for the destination measurement")
    parser.add_argument("--expected-digest")
    parser.add_argument("--actor")
    parser.add_argument("--reason")
    parser.add_argument("--window-seconds", type=int)
    parser.add_argument("--report", type=Path, help="New file receiving the restore report")
    parser.add_argument("--external-client", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--client-directory", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--docker-image")
    parser.add_argument("--docker-network")
    parser.add_argument("--docker-dbname")
    args = parser.parse_args()
    config = validate_test_database_environment()
    destination_address = database_address(make_url(config.migration_database_url))
    bundle = args.bundle.absolute()
    if args.measure_destination:
        if args.output is None:
            parser.error("--measure-destination requires --output with a new directory")
        if any((args.binding, args.expected_digest, args.actor, args.reason, args.window_seconds)):
            parser.error("Restore options cannot be used with --measure-destination")
        manifest = read_bundle_manifest(bundle)
        root = fresh_destination_root(args.destination_root)
        report = write_destination_measurement(
            manifest,
            destination_root=root,
            destination_address=destination_address,
            output=args.output.absolute(),
        )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    if not all((args.actor, args.reason, args.window_seconds)):
        parser.error("Restore requires --actor, --reason and --window-seconds")
    if not 0 < args.window_seconds <= MAX_WINDOW_SECONDS:
        parser.error(f"--window-seconds must be in 1..{MAX_WINDOW_SECONDS}")
    if (args.binding is None) != (args.expected_digest is None):
        parser.error("--binding and --expected-digest go together")
    docker_options = (args.docker_image, args.docker_network, args.docker_dbname)
    if any(docker_options) and not all(docker_options):
        parser.error("--docker-image, --docker-network and --docker-dbname go together")
    if not args.actor.strip() or not args.reason.strip():
        parser.error("--actor and --reason must not be blank")
    if args.report is not None and args.report.exists():
        parser.error("--report must name a new file")
    try:
        client_dbname(make_url(config.migration_database_url))
        if args.docker_dbname:
            client_dbname(make_url(args.docker_dbname))
    except OperatorDatabaseError as error:
        parser.error(str(error))
    binding = None
    if args.binding is not None:
        plan = RestoreBindingPlan.model_validate_json(_read(args.binding))
        binding = (plan, args.expected_digest)
    report = restore_bundle(
        config,
        bundle=bundle,
        destination_root=args.destination_root,
        binding=binding,
        actor=args.actor,
        reason=args.reason,
        docker=docker_options if args.docker_image else None,
        window_seconds=args.window_seconds,
        external_client=args.external_client,
        client_directory=args.client_directory,
    )
    payload = json.dumps(report, indent=2, sort_keys=True)
    if args.report is not None:
        write_private_text(args.report, payload)
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
