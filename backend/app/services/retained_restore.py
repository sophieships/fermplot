"""Restore one bundle into a freshly created guarded target and bind its destination volume.

Every schema, data, graph and accounting row is restored exactly as dumped except the
one ``TABLE DATA`` entry for ``retained_storage_capacity``, whose full source record stays
in the unchanged dump and bundle manifest. The destination volume is bound by a first
insert whose measurement digest is the operator's reviewed plan for that volume: it names
the backup, the original capacity record, the destination measurement and the fact of a
first binding, never the source hardware's approval. An established device identity is never
updated, relabelled or removed (docs/ops/retained-storage.md).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.models.domain import (
    AuditAction,
    RetainedStorageCapacity,
    ScientificStorageReservation,
    TargetType,
)
from app.schemas.retained_storage_configuration import (
    CapacityRecord,
    DestinationMeasurement,
    RestoreBindingPlan,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.retained_backup import (
    Checkpoint,
    RequiredFile,
    copy_verified,
    enumerate_required_files,
    iterate_inventory,
    snapshot_context,
)
from app.services.retained_storage import _safe_path
from app.services.retained_storage_operations import document_digest, measure_volume

CAPACITY_DATA_ENTRY = re.compile(r"^\d+; \d+ \d+ TABLE DATA public retained_storage_capacity ")
COMPARED_CONTEXT_KEYS = (
    "schema_revision",
    "catalogue_epoch",
    "catalogue_fingerprint",
    "counts",
    "reservations",
    "remaining_bytes",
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


def restore_files(
    bundle: Path, destination_root: Path, *, expected_count: int, checkpoint: Checkpoint
) -> tuple[int, int]:
    """Copy every inventoried file to the destination root, verifying digests and paths.

    Both the bundle-side and destination-side paths of every key must stay inside their
    roots without symlinks, keys must be unique, and the inventory must hold exactly the
    count the manifest recorded. Returns the copied count and bytes.

    Raises:
        RetainedRestoreError: A key repeats or the inventory's length differs.
        RetainedStorageError: A key escapes its root or crosses a symlink.
    """
    files = bundle / "files"
    seen: set[str] = set()
    total = 0
    for item in iterate_inventory(bundle):
        checkpoint()
        if item.key in seen or len(seen) >= expected_count:
            raise RetainedRestoreError("bundle inventory repeats a key or exceeds its count")
        seen.add(item.key)
        source = _safe_path(files / item.key, files)
        destination = _safe_path(destination_root / item.key, destination_root)
        expected = RequiredFile(item.key, item.role, item.sha256, item.bytes, True)
        total += copy_verified(source, destination, expected, checkpoint=checkpoint).bytes
    if len(seen) != expected_count:
        raise RetainedRestoreError("bundle inventory is shorter than its manifest records")
    return len(seen), total


def verify_file_closure(db: Session, destination_root: Path, *, checkpoint: Checkpoint) -> int:
    """Every blob and pin the restored database references must exist at the destination."""
    missing = 0
    for expected in enumerate_required_files(
        db, storage_root=destination_root, checkpoint=checkpoint
    ).values():
        if (
            expected.required
            and not _safe_path(destination_root / expected.key, destination_root).is_file()
        ):
            missing += 1
    if missing:
        raise RetainedRestoreError(f"{missing} required files are absent after restore")
    return missing


def source_capacity(manifest: dict) -> CapacityRecord | None:
    """The source capacity record a bundle carries, or None when the source had none."""
    record = manifest["source"]["capacity"]
    return None if record is None else CapacityRecord.model_validate(record)


def measure_destination(
    manifest: dict, *, destination_root: Path, destination_address: str
) -> DestinationMeasurement | None:
    """Observe the fresh destination volume the operator must review before first binding."""
    capacity = source_capacity(manifest)
    if capacity is None:
        return None
    return DestinationMeasurement(
        schema_version=1,
        kind="restore_destination",
        backup_id=UUID(manifest["backup_id"]),
        bundle_digest=manifest["bundle_digest"],
        source_capacity=capacity,
        source_address=manifest["source_address"],
        source_root=manifest["storage_root"],
        destination_address=destination_address,
        volume=measure_volume(destination_root),
        required_reserve_bytes=manifest["source"]["remaining_bytes"],
    )


def binding_template(measurement: DestinationMeasurement) -> dict:
    """A binding plan pre-filled with the measured destination; the operator chooses the floor."""
    return {
        "schema_version": 1,
        "kind": "restore_binding",
        "backup_id": str(measurement.backup_id),
        "bundle_digest": measurement.bundle_digest,
        "source_capacity": measurement.source_capacity.model_dump(mode="json"),
        "destination_address": measurement.destination_address,
        "destination_root": measurement.volume.root,
        "destination_device": measurement.volume.device,
        "measurement_digest": document_digest(measurement),
        "measured_available_bytes": measurement.volume.available_bytes,
        "required_reserve_bytes": measurement.required_reserve_bytes,
        "minimum_free_bytes": None,
        "rationale": None,
    }


def check_binding_plan(
    plan: RestoreBindingPlan,
    *,
    expected_digest: str,
    manifest: dict,
    destination_root: Path,
    destination_address: str,
) -> tuple[str, int, int]:
    """Verify a reviewed binding plan against the bundle and the live destination volume.

    Returns the plan digest, the destination device and the available bytes just measured.

    Raises:
        RetainedRestoreError: The plan was not reviewed against this bundle, destination or
            device, or the destination's current headroom cannot preserve every restored
            charge under the reviewed floor.
    """
    digest = document_digest(plan)
    if digest != expected_digest:
        raise RetainedRestoreError("reviewed binding plan digest does not match")
    if (str(plan.backup_id), plan.bundle_digest) != (
        manifest["backup_id"],
        manifest["bundle_digest"],
    ):
        raise RetainedRestoreError("binding plan was reviewed against another bundle")
    if plan.source_capacity != source_capacity(manifest):
        raise RetainedRestoreError("binding plan carries another source capacity record")
    if plan.required_reserve_bytes != manifest["source"]["remaining_bytes"]:
        raise RetainedRestoreError("binding plan carries another required reserve")
    volume = measure_volume(destination_root)
    if (plan.destination_root, plan.destination_address) != (volume.root, destination_address):
        raise RetainedRestoreError("binding plan was reviewed for another destination")
    if plan.destination_device != volume.device:
        raise RetainedRestoreError(
            f"destination root is on device {volume.device}, not the reviewed "
            f"{plan.destination_device}"
        )
    if volume.available_bytes - plan.minimum_free_bytes < plan.required_reserve_bytes:
        raise RetainedRestoreError(
            f"destination headroom {volume.available_bytes} minus floor "
            f"{plan.minimum_free_bytes} cannot preserve the restored reserve of "
            f"{plan.required_reserve_bytes} bytes"
        )
    return digest, volume.device, volume.available_bytes


def bind_destination_capacity(
    db: Session,
    *,
    plan: RestoreBindingPlan,
    expected_digest: str,
    manifest: dict,
    destination_root: Path,
    destination_address: str,
    actor: str,
    reason: str,
    restore_toc_digest: str,
) -> dict:
    """First-insert the capacity row for the reviewed destination; the caller commits.

    The reserve is the exact restored ``SUM(remaining_bytes)`` over every reservation state,
    so the deferred accounting trigger proves the restored ledger still sums to it.

    Raises:
        RetainedRestoreError: A capacity row exists, the restored reserve differs from the
            plan, or the plan does not fit this bundle and destination.
    """
    if not actor.strip() or not reason.strip():
        raise RetainedRestoreError("operator identity and review reason are required")
    plan_digest, device, available = check_binding_plan(
        plan,
        expected_digest=expected_digest,
        manifest=manifest,
        destination_root=destination_root,
        destination_address=destination_address,
    )
    if db.get(RetainedStorageCapacity, 1) is not None:
        raise RetainedRestoreError("destination capacity row already exists")
    restored_reserve = int(
        db.execute(
            select(func.coalesce(func.sum(ScientificStorageReservation.remaining_bytes), 0))
        ).scalar_one()
    )
    if restored_reserve != plan.required_reserve_bytes:
        raise RetainedRestoreError("restored reservations do not sum to the reviewed reserve")
    db.add(
        RetainedStorageCapacity(
            id=1,
            volume_device=device,
            minimum_free_bytes=plan.minimum_free_bytes,
            reserved_bytes=restored_reserve,
            measurement_digest=plan_digest,
            configured_at=datetime.now(timezone.utc),
        )
    )
    db.flush()
    provenance = {
        "first_binding_of_restored_copy": True,
        "restored_from_backup_id": manifest["backup_id"],
        "bundle_digest": manifest["bundle_digest"],
        "restore_toc_digest": restore_toc_digest,
        "binding_plan_digest": plan_digest,
        "source_address": manifest["source_address"],
        "source_root": manifest["storage_root"],
        "source_capacity": plan.source_capacity.model_dump(mode="json"),
        "destination_address": destination_address,
        "destination_root": str(destination_root),
        "destination_volume_device": device,
        "devices_differ": device != plan.source_capacity.volume_device,
        "same_mount_path": str(destination_root) == manifest["storage_root"],
        "measured_available_bytes": available,
        "minimum_free_bytes": plan.minimum_free_bytes,
        "reserved_bytes": restored_reserve,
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
