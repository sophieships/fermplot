"""Measure the retained volume and apply one reviewed capacity floor and workspace allowance.

The measurement reports arithmetic over what the host and database actually hold; it
invents no policy. Apply re-reads the same state under row locks, refuses when it differs
from what the operator reviewed or from the ledger it must describe, never releases or
relabels a reservation, and stages the strict audit last (docs/ops/retained-storage.md).
Approval grants a new workspace the deployment's configured default allowance, if any.
"""

from __future__ import annotations

import os
import platform
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import SQLColumnExpression, func, select, text
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.env import env_int
from app.models.domain import (
    ArtifactMaterialization,
    AuditAction,
    RetainedStorageCapacity,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
    ScientificStorageBudget,
    ScientificStorageReservation,
    TargetType,
    UploadedFile,
)
from app.schemas.retained_storage_configuration import (
    BudgetRecord,
    CapacityRecord,
    DatabaseIdentity,
    LedgerTotals,
    OtherBudget,
    PlanArithmetic,
    ReservationTotals,
    RetainedStorageApplyResult,
    RetainedStorageMeasurement,
    RetainedStoragePlan,
    VolumeMeasurement,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_readiness import readiness_digest

CHUNK_TREE = ".scientific-inputs"
MAX_OTHER_BUDGETS = 1000
MAX_CHUNK_TREE_FILES = 200_000
MEMBERSHIP_BATCH = 500
DEFAULT_ALLOWANCE_ENV = "RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES"


def document_digest(document: BaseModel) -> str:
    """Content identity of one measurement, plan or result document."""
    return readiness_digest(document.model_dump(mode="json"))


def checkpoint(deadline: float, code: str) -> None:
    """Refuse to continue past the operation's one wall-clock deadline."""
    if monotonic() > deadline:
        raise RetainedStorageError(code)


def measure_volume(storage_root: Path) -> VolumeMeasurement:
    """Stat the canonical retained root as the writer sees it."""
    started = monotonic()
    root = storage_root.resolve()
    if root != storage_root.absolute() or root.is_symlink():
        raise RetainedStorageError("retained_path_invalid")
    device = root.stat().st_dev
    volume = os.statvfs(root)
    return VolumeMeasurement(
        platform=platform.platform(),
        kernel=platform.release(),
        root=str(root),
        device=device,
        filesystem_bytes=volume.f_blocks * volume.f_frsize,
        available_bytes=volume.f_bavail * volume.f_frsize,
        measured_at=utc_now(),
        duration_ms=int((monotonic() - started) * 1000),
    )


def _capacity_record(row: RetainedStorageCapacity) -> CapacityRecord:
    return CapacityRecord(
        volume_device=row.volume_device,
        minimum_free_bytes=row.minimum_free_bytes,
        reserved_bytes=row.reserved_bytes,
        measurement_digest=row.measurement_digest,
    )


def _budget_record(row: ScientificStorageBudget) -> BudgetRecord:
    return BudgetRecord(
        retained_limit_bytes=row.retained_limit_bytes,
        accounted_bytes=row.accounted_bytes,
        reserved_bytes=row.reserved_bytes,
        measurement_digest=row.measurement_digest,
    )


def _reservation_totals(db: Session, workspace_id: UUID | None) -> ReservationTotals:
    reservation = ScientificStorageReservation
    scope = [] if workspace_id is None else [reservation.workspace_id == workspace_id]
    remaining = func.sum(reservation.remaining_bytes)
    active = reservation.state == "active"
    scalar = reservation.purpose == "scalar"
    row = db.execute(
        select(
            func.count(),
            func.coalesce(remaining, 0),
            func.coalesce(remaining.filter(scalar), 0),
            func.count().filter(active),
            func.coalesce(remaining.filter(active), 0),
            func.coalesce(remaining.filter(active, reservation.purpose == "upload"), 0),
            func.coalesce(remaining.filter(active, scalar), 0),
            func.count().filter(reservation.state == "published"),
            func.count().filter(reservation.state == "abandoned"),
        ).where(*scope)
    ).one()
    return ReservationTotals(
        reservation_count=row[0],
        remaining_bytes=int(row[1]),
        scalar_remaining_bytes=int(row[2]),
        active_count=row[3],
        active_remaining_bytes=int(row[4]),
        upload_active_remaining_bytes=int(row[5]),
        scalar_active_remaining_bytes=int(row[6]),
        published_count=row[7],
        abandoned_count=row[8],
    )


def _count_and_sum(
    db: Session,
    model: type[ScientificBlob | UploadedFile | ArtifactMaterialization],
    column: SQLColumnExpression[int | None],
    workspace_id: UUID | None,
) -> tuple[int, int]:
    scope = [] if workspace_id is None else [model.workspace_id == workspace_id]
    row = db.execute(select(func.count(), func.coalesce(func.sum(column), 0)).where(*scope)).one()
    return row[0], int(row[1])


def _count(
    db: Session,
    model: type[
        ScientificInputManifest
        | ScientificManifestChunk
        | ScientificManifestSource
        | ScientificStorageBudget
    ],
    workspace_id: UUID | None = None,
) -> int:
    scope = [] if workspace_id is None else [model.workspace_id == workspace_id]
    return db.execute(select(func.count()).select_from(model).where(*scope)).scalar_one()


def _ledger_totals(db: Session, workspace_id: UUID | None) -> LedgerTotals:
    blob_count, blob_bytes = _count_and_sum(
        db, ScientificBlob, ScientificBlob.byte_length, workspace_id
    )
    upload_count, upload_bytes = _count_and_sum(
        db, UploadedFile, UploadedFile.file_size, workspace_id
    )
    payload_count, payload_bytes = _count_and_sum(
        db, ArtifactMaterialization, ArtifactMaterialization.payload_bytes, workspace_id
    )
    return LedgerTotals(
        blob_count=blob_count,
        blob_bytes=blob_bytes,
        manifest_count=_count(db, ScientificInputManifest, workspace_id),
        chunk_count=_count(db, ScientificManifestChunk, workspace_id),
        source_pin_count=_count(db, ScientificManifestSource, workspace_id),
        upload_count=upload_count,
        upload_bytes=upload_bytes,
        artifact_payload_count=payload_count,
        artifact_payload_bytes=payload_bytes,
    )


def _database_identity(db: Session) -> DatabaseIdentity:
    row = db.execute(
        text(
            "SELECT current_database(), current_setting('server_version_num')::integer, "
            "pg_database_size(current_database()), "
            "(SELECT version_num FROM alembic_version)"
        )
    ).one()
    return DatabaseIdentity(
        database=row[0], server_version_num=row[1], size_bytes=row[2], schema_revision=row[3]
    )


def _ledgered_keys(db: Session, workspace_id: UUID, keys: list[str]) -> set[str]:
    return set(
        db.execute(
            select(ScientificBlob.storage_key).where(
                ScientificBlob.workspace_id == workspace_id, ScientificBlob.storage_key.in_(keys)
            )
        ).scalars()
    )


def unledgered_chunk_bytes(db: Session, storage_root: Path, *, deadline: float) -> int:
    """Bytes under the chunk tree that no blob row claims: pending or orphaned, never garbage.

    The tree is walked in bounded batches against the ledger; more files than
    ``MAX_CHUNK_TREE_FILES`` or a passed deadline refuses the measurement rather than
    reporting a partial number.
    """
    tree = storage_root / CHUNK_TREE
    total = 0
    seen = 0
    for workspace_dir in sorted(tree.iterdir()) if tree.is_dir() else []:
        if workspace_dir.is_symlink() or not workspace_dir.is_dir():
            continue
        try:
            workspace_id = UUID(workspace_dir.name)
        except ValueError:
            raise RetainedStorageError("retained_chunk_tree_malformed") from None
        batch: list[tuple[str, int]] = []
        for directory, _, names in os.walk(workspace_dir):
            checkpoint(deadline, "retained_measurement_deadline")
            for name in names:
                path = Path(directory) / name
                if path.is_symlink() or not path.is_file():
                    continue
                seen += 1
                if seen > MAX_CHUNK_TREE_FILES:
                    raise RetainedStorageError("retained_chunk_tree_too_large")
                batch.append((str(path.relative_to(storage_root)), path.stat().st_size))
                if len(batch) == MEMBERSHIP_BATCH:
                    total += _unledgered_batch(db, workspace_id, batch)
                    batch = []
        total += _unledgered_batch(db, workspace_id, batch)
    return total


def _unledgered_batch(db: Session, workspace_id: UUID, batch: list[tuple[str, int]]) -> int:
    if not batch:
        return 0
    ledgered = _ledgered_keys(db, workspace_id, [key for key, _ in batch])
    return sum(size for key, size in batch if key not in ledgered)


def measure(
    db: Session, *, workspace_id: UUID, storage_root: Path, deadline: float
) -> RetainedStorageMeasurement:
    """Observe volume, database and accounting state without writing anything.

    Raises:
        RetainedStorageError: More than ``MAX_OTHER_BUDGETS`` other workspaces are
            configured, the chunk tree exceeds its bound, or the deadline passed.
    """
    volume = measure_volume(storage_root)
    budget_count = _count(db, ScientificStorageBudget)
    if budget_count > MAX_OTHER_BUDGETS + 1:
        raise RetainedStorageError("retained_budget_count_too_large")
    other_budgets = tuple(
        OtherBudget(
            workspace_id=row.workspace_id,
            retained_limit_bytes=row.retained_limit_bytes,
            accounted_bytes=row.accounted_bytes,
            reserved_bytes=row.reserved_bytes,
        )
        for row in db.execute(
            select(ScientificStorageBudget)
            .where(ScientificStorageBudget.workspace_id != workspace_id)
            .order_by(ScientificStorageBudget.workspace_id)
        ).scalars()
    )
    capacity = db.get(RetainedStorageCapacity, 1)
    budget = db.get(ScientificStorageBudget, workspace_id)
    measurement = RetainedStorageMeasurement(
        schema_version=1,
        workspace_id=workspace_id,
        volume=volume,
        database=_database_identity(db),
        capacity=None if capacity is None else _capacity_record(capacity),
        budget=None if budget is None else _budget_record(budget),
        budget_count=budget_count,
        volume_reservations=_reservation_totals(db, None),
        workspace_reservations=_reservation_totals(db, workspace_id),
        volume_ledger=_ledger_totals(db, None),
        workspace_ledger=_ledger_totals(db, workspace_id),
        other_budgets=other_budgets,
        unledgered_chunk_bytes=unledgered_chunk_bytes(db, storage_root, deadline=deadline),
    )
    checkpoint(deadline, "retained_measurement_deadline")
    return measurement


def plan_template(measurement: RetainedStorageMeasurement) -> dict:
    """A plan pre-filled with the reviewed state; the operator supplies the three choices."""
    return {
        "schema_version": 1,
        "database": measurement.database.database,
        "workspace_id": str(measurement.workspace_id),
        "root": measurement.volume.root,
        "device": measurement.volume.device,
        "measurement_digest": document_digest(measurement),
        "expected_capacity": (
            measurement.capacity.model_dump(mode="json") if measurement.capacity else None
        ),
        "expected_budget": (
            measurement.budget.model_dump(mode="json") if measurement.budget else None
        ),
        "expected_volume_remaining_bytes": measurement.volume_reservations.remaining_bytes,
        "expected_workspace_blob_bytes": measurement.workspace_ledger.blob_bytes,
        "expected_workspace_scalar_remaining_bytes": (
            measurement.workspace_reservations.scalar_remaining_bytes
        ),
        "minimum_free_bytes": None,
        "retained_limit_bytes": None,
        "rationale": None,
    }


def evaluate_plan(
    plan: RetainedStoragePlan,
    *,
    available_bytes: int,
    total_remaining_reserve_bytes: int,
    workspace_accounted_bytes: int,
    workspace_remaining_bytes: int,
) -> PlanArithmetic:
    """Check a plan against measured headroom; refuse a floor or allowance the volume cannot hold.

    Raises:
        ValueError: The floor and outstanding reserve exceed available bytes, the allowance
            is below what the workspace already holds, or its additional allowance exceeds
            the volume's headroom for new reservations.
    """
    headroom = available_bytes - plan.minimum_free_bytes - total_remaining_reserve_bytes
    committed = workspace_accounted_bytes + workspace_remaining_bytes
    if headroom < 0:
        raise ValueError(
            f"floor {plan.minimum_free_bytes} plus outstanding reserve "
            f"{total_remaining_reserve_bytes} exceeds available {available_bytes} bytes"
        )
    if plan.retained_limit_bytes < committed:
        raise ValueError(
            f"allowance {plan.retained_limit_bytes} is below the workspace's committed "
            f"{committed} bytes; a quota cannot release or relabel existing evidence"
        )
    additional = plan.retained_limit_bytes - committed
    if additional > headroom:
        raise ValueError(
            f"additional allowance {additional} exceeds the volume's {headroom} bytes of "
            "headroom for new reservations"
        )
    return PlanArithmetic(
        available_bytes=available_bytes,
        total_remaining_reserve_bytes=total_remaining_reserve_bytes,
        volume_available_for_new_reservations=headroom,
        workspace_committed_bytes=committed,
        additional_allowance_bytes=additional,
    )


@dataclass(frozen=True)
class AccountingState:
    """The locked accounting rows and ledger sums an apply compares against its plan.

    Remaining sums cover every reservation state, as the frozen triggers count them.
    ``retained_evidence`` says whether any reservation, blob, manifest or budget exists
    anywhere; ``workspace_evidence`` the same for the selected workspace.
    """

    capacity: CapacityRecord | None
    budget: BudgetRecord | None
    volume_remaining_bytes: int
    workspace_blob_bytes: int
    workspace_scalar_remaining_bytes: int
    retained_evidence: bool
    workspace_evidence: bool


Decision = Literal["apply", "already_applied"]


def decide(plan: RetainedStoragePlan, state: AccountingState, *, device: int) -> Decision:
    """Whether the live state is the reviewed before-state, the applied after-state, or neither.

    Raises:
        ValueError: The root is on another device than the plan or than an existing
            capacity row; a missing row would be created over existing retained evidence;
            persisted counters disagree with the ledger; or the accounting differs from
            what the plan reviewed.
    """
    if device != plan.device:
        raise ValueError(
            f"root is on device {device}, not the reviewed {plan.device}; a moved volume is "
            "bound only through the fresh-target restore path"
        )
    if state.capacity is not None and state.capacity.volume_device != device:
        raise ValueError(
            f"capacity is bound to device {state.capacity.volume_device}, not the root's "
            f"{device}; a moved volume is bound only through the fresh-target restore path"
        )
    if state.capacity is None and state.retained_evidence:
        raise ValueError(
            "retained evidence exists without a capacity row; ordinary first configuration "
            "cannot adopt it, only the fresh-target restore path may bind this volume"
        )
    if state.budget is None and state.workspace_evidence:
        raise ValueError(
            "the workspace holds retained evidence without a budget row; refusing to "
            "initialize an allowance over it"
        )
    if state.capacity is not None and state.capacity.reserved_bytes != state.volume_remaining_bytes:
        raise ValueError("capacity reserved_bytes differs from the reservations' remaining sum")
    if state.budget is not None and (state.budget.accounted_bytes, state.budget.reserved_bytes) != (
        state.workspace_blob_bytes,
        state.workspace_scalar_remaining_bytes,
    ):
        raise ValueError("budget counters differ from the workspace's blob and scalar sums")
    sums = (
        state.volume_remaining_bytes,
        state.workspace_blob_bytes,
        state.workspace_scalar_remaining_bytes,
    )
    expected_sums = (
        plan.expected_volume_remaining_bytes,
        plan.expected_workspace_blob_bytes,
        plan.expected_workspace_scalar_remaining_bytes,
    )
    if sums != expected_sums:
        raise ValueError("reservation or ledger sums changed since the reviewed measurement")
    if state.capacity == plan.expected_capacity and state.budget == plan.expected_budget:
        return "apply"
    applied_capacity = CapacityRecord(
        volume_device=plan.device,
        minimum_free_bytes=plan.minimum_free_bytes,
        reserved_bytes=plan.expected_volume_remaining_bytes,
        measurement_digest=plan.measurement_digest,
    )
    applied_budget = BudgetRecord(
        retained_limit_bytes=plan.retained_limit_bytes,
        accounted_bytes=plan.expected_workspace_blob_bytes,
        reserved_bytes=plan.expected_workspace_scalar_remaining_bytes,
        measurement_digest=plan.measurement_digest,
    )
    if state.capacity == applied_capacity and state.budget == applied_budget:
        return "already_applied"
    raise ValueError("capacity or budget rows differ from both the reviewed and applied state")


def _locked_state(db: Session, workspace_id: UUID) -> AccountingState:
    capacity = db.execute(
        select(RetainedStorageCapacity).where(RetainedStorageCapacity.id == 1).with_for_update()
    ).scalar_one_or_none()
    budget = db.execute(
        select(ScientificStorageBudget)
        .where(ScientificStorageBudget.workspace_id == workspace_id)
        .with_for_update()
    ).scalar_one_or_none()
    volume = _reservation_totals(db, None)
    workspace = _reservation_totals(db, workspace_id)
    volume_ledger = _ledger_totals(db, None)
    workspace_ledger = _ledger_totals(db, workspace_id)
    return AccountingState(
        capacity=None if capacity is None else _capacity_record(capacity),
        budget=None if budget is None else _budget_record(budget),
        volume_remaining_bytes=volume.remaining_bytes,
        workspace_blob_bytes=workspace_ledger.blob_bytes,
        workspace_scalar_remaining_bytes=workspace.scalar_remaining_bytes,
        retained_evidence=bool(
            volume.reservation_count
            or volume_ledger.blob_count
            or volume_ledger.manifest_count
            or _count(db, ScientificStorageBudget)
        ),
        workspace_evidence=bool(
            workspace.reservation_count
            or workspace_ledger.blob_count
            or workspace_ledger.manifest_count
        ),
    )


def apply_plan(
    db: Session,
    plan: RetainedStoragePlan,
    *,
    storage_root: Path,
    expected_digest: str,
    actor: str,
    reason: str,
) -> RetainedStorageApplyResult:
    """Apply one reviewed plan under row locks; the caller holds whole-volume exclusion.

    The caller commits. Nothing is written unless the live state is exactly the reviewed
    before-state; an already-applied plan is reported without changes.

    Raises:
        ValueError: The digest, actor, reason, database, root, device, accounting or
            current headroom does not support the reviewed operation.
    """
    if document_digest(plan) != expected_digest:
        raise ValueError("Reviewed plan digest does not match")
    if not actor.strip() or not reason.strip():
        raise ValueError("Operator identity and review reason are required")
    volume = measure_volume(storage_root)
    if volume.root != plan.root:
        raise ValueError(f"root {volume.root} is not the reviewed {plan.root}")
    database = _database_identity(db)
    if database.database != plan.database:
        raise ValueError(f"database {database.database} is not the reviewed {plan.database}")
    state = _locked_state(db, plan.workspace_id)
    decision = decide(plan, state, device=volume.device)
    arithmetic = evaluate_plan(
        plan,
        available_bytes=volume.available_bytes,
        total_remaining_reserve_bytes=state.volume_remaining_bytes,
        workspace_accounted_bytes=state.workspace_blob_bytes,
        workspace_remaining_bytes=state.workspace_scalar_remaining_bytes,
    )
    plan_digest = document_digest(plan)
    if decision == "already_applied":
        assert state.capacity is not None and state.budget is not None, "matched applied rows"
        return RetainedStorageApplyResult(
            schema_version=1,
            applied=False,
            workspace_id=plan.workspace_id,
            plan_digest=plan_digest,
            capacity=state.capacity,
            budget=state.budget,
            arithmetic=arithmetic,
        )

    now = utc_now()
    capacity = db.get(RetainedStorageCapacity, 1)
    if capacity is None:
        capacity = RetainedStorageCapacity(
            id=1,
            volume_device=volume.device,
            minimum_free_bytes=plan.minimum_free_bytes,
            reserved_bytes=state.volume_remaining_bytes,
            measurement_digest=plan.measurement_digest,
            configured_at=now,
        )
        db.add(capacity)
    else:
        capacity.minimum_free_bytes = plan.minimum_free_bytes
        capacity.measurement_digest = plan.measurement_digest
        capacity.configured_at = now
    budget = db.get(ScientificStorageBudget, plan.workspace_id)
    if budget is None:
        budget = ScientificStorageBudget(
            workspace_id=plan.workspace_id,
            retained_limit_bytes=plan.retained_limit_bytes,
            accounted_bytes=state.workspace_blob_bytes,
            reserved_bytes=state.workspace_scalar_remaining_bytes,
            measurement_digest=plan.measurement_digest,
            configured_at=now,
        )
        db.add(budget)
    else:
        budget.retained_limit_bytes = plan.retained_limit_bytes
        budget.measurement_digest = plan.measurement_digest
        budget.configured_at = now
    db.flush()

    result = RetainedStorageApplyResult(
        schema_version=1,
        applied=True,
        workspace_id=plan.workspace_id,
        plan_digest=plan_digest,
        capacity=_capacity_record(capacity),
        budget=_budget_record(budget),
        arithmetic=arithmetic,
    )
    ctx = AuditContext(actor_name=actor.strip(), source="system", request_id=plan_digest[:32])
    detail = {"plan_digest": plan_digest, "reason": reason.strip(), "root": plan.root}
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE if state.capacity else AuditAction.CREATE,
        target_type=TargetType.RETAINED_STORAGE,
        target_id="capacity:1",
        before=state.capacity.model_dump(mode="json") if state.capacity else None,
        after=result.capacity.model_dump(mode="json") | detail,
        strict=True,
    )
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE if state.budget else AuditAction.CREATE,
        target_type=TargetType.RETAINED_STORAGE,
        target_id=f"budget:{plan.workspace_id}",
        before=state.budget.model_dump(mode="json") if state.budget else None,
        after=result.budget.model_dump(mode="json") | detail,
        workspace_id=plan.workspace_id,
        strict=True,
    )
    return result


def default_workspace_allowance_bytes() -> int | None:
    """Return ``RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES``, or ``None`` when unset.

    Raises:
        RuntimeError: If the variable is set to something other than a positive
            whole number of bytes.
    """
    return env_int(
        DEFAULT_ALLOWANCE_ENV,
        default=None,
        minimum=0,
        blank="default",
        invalid="must be a whole number of bytes",
        below_minimum="must be a positive number of bytes",
    )


def grant_default_workspace_budget(
    db: Session, ctx: AuditContext, workspace_id: UUID
) -> BudgetRecord | None:
    """Give a workspace created in this transaction the deployment's default allowance.

    Nothing is written when the allowance is unset or no capacity row exists: a budget
    created before the capacity row would block the first capacity apply. The caller
    commits; the strict audit is staged with the budget.
    """
    limit = default_workspace_allowance_bytes()
    if limit is None or db.get(RetainedStorageCapacity, 1) is None:
        return None
    budget = ScientificStorageBudget(
        workspace_id=workspace_id,
        retained_limit_bytes=limit,
        accounted_bytes=0,
        reserved_bytes=0,
        measurement_digest=readiness_digest(
            {"policy": DEFAULT_ALLOWANCE_ENV, "retained_limit_bytes": limit}
        ),
        configured_at=utc_now(),
    )
    db.add(budget)
    db.flush()
    record = _budget_record(budget)
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.RETAINED_STORAGE,
        target_id=f"budget:{workspace_id}",
        after=record.model_dump(mode="json") | {"policy": DEFAULT_ALLOWANCE_ENV},
        workspace_id=workspace_id,
        strict=True,
    )
    return record
