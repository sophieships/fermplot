"""Reviewable documents for measuring the retained volume and applying one allowance.

A measurement is what the operator command observed; a plan is what the operator reviewed
and chose, pinned to that measurement's digest and to the exact accounting state it saw.
Every byte value is an exact integer and unknown fields fail, so a rounded display value or
an extra key cannot be applied by accident.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from app.schemas.common import ClosedStrict, Digest


Bytes = Annotated[int, Field(ge=0)]
PositiveBytes = Annotated[int, Field(gt=0)]
Rationale = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class VolumeMeasurement(ClosedStrict):
    """What ``statvfs`` and ``stat`` reported for the canonical retained root."""

    platform: str
    kernel: str
    root: str
    device: int
    filesystem_bytes: Bytes
    available_bytes: Bytes
    measured_at: datetime
    duration_ms: Bytes


class DatabaseIdentity(ClosedStrict):
    """The database the measurement read, without credentials or host routing."""

    database: str
    server_version_num: int
    size_bytes: Bytes
    schema_revision: str


class CapacityRecord(ClosedStrict):
    """The singleton ``retained_storage_capacity`` row as observed or expected."""

    volume_device: int
    minimum_free_bytes: Bytes
    reserved_bytes: Bytes
    measurement_digest: Digest


class BudgetRecord(ClosedStrict):
    """One workspace's ``scientific_storage_budgets`` row as observed or expected."""

    retained_limit_bytes: PositiveBytes
    accounted_bytes: Bytes
    reserved_bytes: Bytes
    measurement_digest: Digest


class OtherBudget(ClosedStrict):
    """Another workspace's allowance, reported so the operator can review allocation."""

    workspace_id: UUID
    retained_limit_bytes: PositiveBytes
    accounted_bytes: Bytes
    reserved_bytes: Bytes


class ReservationTotals(ClosedStrict):
    """Reservation ledger sums.

    ``remaining_bytes`` sums every state, which is the sum the frozen accounting triggers
    compare against; the active fields break that charge down by what is still in flight.
    """

    reservation_count: Bytes
    remaining_bytes: Bytes
    scalar_remaining_bytes: Bytes
    active_count: Bytes
    active_remaining_bytes: Bytes
    upload_active_remaining_bytes: Bytes
    scalar_active_remaining_bytes: Bytes
    published_count: Bytes
    abandoned_count: Bytes


class LedgerTotals(ClosedStrict):
    """Immutable evidence counts; blobs are counted once whatever pins them.

    ``artifact_payload_*`` report the JSONB artifact evidence this scope holds. Nothing
    charges that growth against the retained allowance yet, so it is observation an
    operator can act on rather than accounting; the decision is recorded in
    ``docs/contracts/artifacts.md``. ``export_*`` report the rendered report export files
    this scope holds on the same observation-only footing.
    """

    blob_count: Bytes
    blob_bytes: Bytes
    manifest_count: Bytes
    chunk_count: Bytes
    source_pin_count: Bytes
    upload_count: Bytes
    upload_bytes: Bytes
    artifact_payload_count: Bytes = 0
    artifact_payload_bytes: Bytes = 0
    export_count: Bytes = 0
    export_bytes: Bytes = 0


class RetainedStorageMeasurement(ClosedStrict):
    """One read-only observation of volume, database and accounting state."""

    schema_version: Literal[1]
    workspace_id: UUID
    volume: VolumeMeasurement
    database: DatabaseIdentity
    capacity: CapacityRecord | None
    budget: BudgetRecord | None
    budget_count: Bytes
    volume_reservations: ReservationTotals
    workspace_reservations: ReservationTotals
    volume_ledger: LedgerTotals
    workspace_ledger: LedgerTotals
    other_budgets: tuple[OtherBudget, ...]
    unledgered_chunk_bytes: Bytes


class RetainedStoragePlan(ClosedStrict):
    """The operator's reviewed floor and allowance, pinned to the state they reviewed.

    ``expected_*`` fields restate the accounting the operator saw; apply refuses when the
    live state differs. A missing capacity or budget row is expected as ``None``, and apply
    then requires the corresponding ledger to hold no retained evidence at all.
    """

    schema_version: Literal[1]
    database: str
    workspace_id: UUID
    root: str
    device: int
    measurement_digest: Digest
    expected_capacity: CapacityRecord | None
    expected_budget: BudgetRecord | None
    expected_volume_remaining_bytes: Bytes
    expected_workspace_blob_bytes: Bytes
    expected_workspace_scalar_remaining_bytes: Bytes
    minimum_free_bytes: Bytes
    retained_limit_bytes: PositiveBytes
    rationale: Rationale


class PlanArithmetic(ClosedStrict):
    """The headroom arithmetic a plan was checked against, in exact bytes."""

    available_bytes: Bytes
    total_remaining_reserve_bytes: Bytes
    volume_available_for_new_reservations: int
    workspace_committed_bytes: Bytes
    additional_allowance_bytes: Bytes


class RetainedStorageApplyResult(ClosedStrict):
    """What one apply left in the database."""

    schema_version: Literal[1]
    applied: bool
    workspace_id: UUID
    plan_digest: Digest
    capacity: CapacityRecord
    budget: BudgetRecord
    arithmetic: PlanArithmetic


class DestinationMeasurement(ClosedStrict):
    """What a fresh restore destination looked like before its first capacity binding."""

    schema_version: Literal[1]
    kind: Literal["restore_destination"]
    backup_id: UUID
    bundle_digest: Digest
    source_capacity: CapacityRecord
    source_address: str
    source_root: str
    destination_address: str
    volume: VolumeMeasurement
    required_reserve_bytes: Bytes


class RestoreBindingPlan(ClosedStrict):
    """The operator's reviewed floor for a restored volume, pinned to its own measurement.

    Its digest becomes the destination capacity row's ``measurement_digest``, so the row
    names the backup it came from, the original capacity it replaces and the measurement
    of the volume it now binds, never the source hardware's approval.
    """

    schema_version: Literal[1]
    kind: Literal["restore_binding"]
    backup_id: UUID
    bundle_digest: Digest
    source_capacity: CapacityRecord
    destination_address: str
    destination_root: str
    destination_device: int
    measurement_digest: Digest
    measured_available_bytes: Bytes
    required_reserve_bytes: Bytes
    minimum_free_bytes: Bytes
    rationale: Rationale
