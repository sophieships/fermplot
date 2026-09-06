"""Restore one bundle into a freshly created guarded target and bind its destination volume.

Every schema, data, graph and accounting row is restored exactly as dumped except the
one ``TABLE DATA`` entry for ``retained_storage_capacity``, whose full source record stays
in the unchanged dump and bundle manifest. The destination volume is bound by a first
insert carrying the source floor, reserve and measurement digest plus explicit restore
provenance; an established device identity is never updated, relabelled or removed
(docs/ops/retained-storage.md).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.models.domain import AuditAction, RetainedStorageCapacity, TargetType
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.retained_backup import (
    CopiedFile,
    RequiredFile,
    copy_verified,
    enumerate_required_files,
    iterate_inventory,
    snapshot_context,
)

CAPACITY_DATA_ENTRY = re.compile(r"^\d+; \d+ \d+ TABLE DATA public retained_storage_capacity ")
COMPARED_CONTEXT_KEYS = (
    "schema_revision",
    "catalogue_epoch",
    "catalogue_fingerprint",
    "counts",
    "reservations",
    "budgets",
)


class RetainedRestoreError(RuntimeError):
    """The destination cannot be proven an exact, isolated restoration of the bundle."""


def derive_restore_list(listing: str) -> str:
    """Comment out exactly the capacity ``TABLE DATA`` entry of a ``pg_restore --list`` listing.

    Raises:
        RetainedRestoreError: The listing has no such entry or more than one.
    """
    lines = []
    omitted = 0
    for line in listing.splitlines():
        if CAPACITY_DATA_ENTRY.match(line):
            omitted += 1
            line = ";" + line
        lines.append(line)
    if omitted != 1:
        raise RetainedRestoreError(
            f"expected exactly one retained_storage_capacity TABLE DATA entry, found {omitted}"
        )
    return "\n".join(lines) + "\n"


def _sanitized(database_url: URL) -> str:
    return URL.create(
        drivername="postgresql",
        username=database_url.username,
        host=database_url.host,
        port=database_url.port,
        database=database_url.database,
        query=database_url.query,
    ).render_as_string(hide_password=False)


def list_command(dump_path: str, *, client: tuple[str, ...] = ("pg_restore",)) -> list[str]:
    """Argv printing the dump's table of contents."""
    return [*client, "--list", dump_path]


def restore_command(
    database_url: URL,
    *,
    dump_path: str,
    list_path: str,
    client: tuple[str, ...] = ("pg_restore",),
) -> list[str]:
    """Argv restoring the reviewed table of contents into the fresh target in one transaction.

    Triggers stay enabled: the dump creates them after the data they guard, and the omitted
    capacity row is bound afterwards under the same constraints every writer meets.
    """
    return [
        *client,
        "--no-owner",
        "--exit-on-error",
        "--single-transaction",
        f"--use-list={list_path}",
        "--dbname",
        _sanitized(database_url),
        dump_path,
    ]


def compare_restored_context(restored: dict, expected: dict) -> None:
    """Require the restored schema, catalogue, graph counts and accounting to match the bundle.

    Raises:
        RetainedRestoreError: The destination already holds a capacity row, or any compared
            field differs from the source snapshot.
    """
    if restored["capacity"] is not None:
        raise RetainedRestoreError(
            "destination already has a retained capacity row; refusing to relabel a volume"
        )
    for key in COMPARED_CONTEXT_KEYS:
        if restored[key] != expected[key]:
            raise RetainedRestoreError(f"restored {key} differs from the bundle's source snapshot")


def verify_restored_database(db: Session, manifest: dict) -> dict:
    """Read the destination's snapshot context and compare it with the bundle's."""
    restored = snapshot_context(db)
    compare_restored_context(restored, manifest["source"])
    return restored


def restore_files(bundle: Path, destination_root: Path) -> list[CopiedFile]:
    """Copy every inventoried file to the destination root, verifying each recorded digest."""
    copied = []
    for item in iterate_inventory(bundle):
        expected = RequiredFile(item.key, item.role, item.sha256, item.bytes, True)
        copied.append(
            copy_verified(bundle / "files" / item.key, destination_root / item.key, expected)
        )
    return copied


def verify_file_closure(db: Session, destination_root: Path) -> int:
    """Every blob and pin the restored database references must exist at the destination."""
    missing = [
        expected.key
        for expected in enumerate_required_files(db, storage_root=destination_root).values()
        if expected.required and not (destination_root / expected.key).is_file()
    ]
    if missing:
        raise RetainedRestoreError(f"{len(missing)} required files are absent after restore")
    return len(missing)


def bind_destination_capacity(
    db: Session,
    *,
    manifest: dict,
    destination_root: Path,
    destination_address: str,
    actor: str,
    reason: str,
) -> dict | None:
    """First-insert the capacity row for the destination device; the caller commits.

    The floor, outstanding reserve and measurement digest are the source record's, so the
    deferred accounting trigger proves the restored reservations still sum to that reserve.
    Returns the provenance recorded, or None when the source had no capacity row.
    """
    source = manifest["source"]["capacity"]
    if source is None:
        return None
    if db.get(RetainedStorageCapacity, 1) is not None:
        raise RetainedRestoreError("destination capacity row already exists")
    device = destination_root.stat().st_dev
    db.add(
        RetainedStorageCapacity(
            id=1,
            volume_device=device,
            minimum_free_bytes=source["minimum_free_bytes"],
            reserved_bytes=source["reserved_bytes"],
            measurement_digest=source["measurement_digest"],
            configured_at=datetime.now(timezone.utc),
        )
    )
    db.flush()
    provenance = {
        "restored_from_backup_id": manifest["backup_id"],
        "bundle_digest": manifest["bundle_digest"],
        "source_address": manifest["source_address"],
        "source_volume_device": source["volume_device"],
        "destination_address": destination_address,
        "destination_root": str(destination_root),
        "destination_volume_device": device,
        "devices_differ": device != source["volume_device"],
        "minimum_free_bytes": source["minimum_free_bytes"],
        "reserved_bytes": source["reserved_bytes"],
        "measurement_digest": source["measurement_digest"],
        "reason": reason.strip(),
    }
    log_event(
        db,
        ctx=AuditContext(
            actor_name=actor.strip(), source="system", request_id=manifest["backup_id"][:32]
        ),
        action=AuditAction.CREATE,
        target_type=TargetType.RETAINED_STORAGE,
        target_id="capacity:1",
        after=provenance,
        strict=True,
    )
    return provenance
