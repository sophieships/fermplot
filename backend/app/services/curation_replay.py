"""Replay stable curated corrections onto a replacement ingestion generation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import NamedTuple, TypedDict, cast
from uuid import UUID

from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from app.models.domain import (
    AuditAction,
    CurationAction,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    OrphanReason,
    TargetType,
    Unit,
)
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import MeasurementSnapshot
from app.services.channel_fetch import CHANNEL_UNIT_SYMBOL
from app.services.curation.points import channel_changed
from app.services.curation_errors import CurationValidationError
from app.services.curation_replay_outcomes import record_replay_outcome
from app.services.curation_target_identity import SourceCell, TargetIdentity, identity_cell
from app.services.point_overrides import (
    clear_source_overrides,
    sets_value,
    write_point_overrides,
)

REPLAYABLE_ACTIONS = frozenset(
    {
        "mark_invalid",
        "mark_suspect",
        "restore_quality",
        "edit_value",
        "remap_metric",
        "reverse_action",
    }
)


class _GenerationColumn(NamedTuple):
    rows: frozenset[int]
    measurement_type_id: UUID
    unit: str | None


class CurationReplaySummary(TypedDict):
    """Action identifiers replayed or orphaned during one replacement attempt."""

    replayed_action_ids: list[str]
    orphaned_action_ids: list[str]


def load_replay_actions(
    db: Session,
    *,
    data_source: DataSource,
) -> list[CurationAction]:
    """Return ordered applied corrections associated with one data source."""
    source_id = str(data_source.id)
    return (
        db.query(CurationAction)
        .filter(
            CurationAction.workspace_id == data_source.workspace_id,
            CurationAction.status == "applied",
            CurationAction.action_type.in_(REPLAYABLE_ACTIONS),
            or_(
                CurationAction.target_identity.contains(
                    [{"kind": "column", "data_source_id": source_id}]
                ),
                CurationAction.target_identity.contains(
                    [{"primary": {"data_source_id": source_id}}]
                ),
            ),
        )
        .order_by(CurationAction.created_at, CurationAction.id)
        .all()
    )


def replay_curation_actions(
    db: Session,
    *,
    job: IngestionJob,
    data_source: DataSource,
    actions: Sequence[CurationAction],
    ctx: AuditContext,
) -> CurationReplaySummary:
    """Keep each correction's overrides on the cells the replacement generation holds.

    An action whose target cells of this source all hold a point in the generation is
    replayed. Quality marks and value edits write their overrides from the after-state.
    A value edit also needs each cell's column to be on the metric and unit its after-state
    names. An action that fails these checks is an orphan and holds no override on this source.
    Each outcome replaces the action's recorded outcome on this source and is audited, an
    orphan with the reason it could not be replayed.
    """
    if not actions:
        return {"replayed_action_ids": [], "orphaned_action_ids": []}
    generation = _generation_columns(db, job, actions, str(data_source.id))
    replayed_action_ids = []
    orphaned_action_ids = []

    for action in actions:
        identities = cast(list[TargetIdentity], action.target_identity or [])
        rejected_identity: str | None = None
        orphan_reason: OrphanReason | None = None
        if action.action_type == "remap_metric":
            if not _column_target_exists(identities, str(data_source.id), generation):
                orphan_reason = OrphanReason.TARGET_MISSING
        else:
            targets = _source_targets(identities, data_source_id=str(data_source.id))
            if not targets:
                continue
            snapshots = None
            try:
                cells = [identity_cell(identity) for identity in targets]
            except CurationValidationError as exc:
                rejected_identity = str(exc)
                orphan_reason = OrphanReason.IDENTITY_REJECTED
            else:
                if all(
                    cell.column_name in generation
                    and cell.row_index in generation[cell.column_name].rows
                    for cell in cells
                ):
                    snapshots = _after_snapshots(action, cells)
                    if snapshots is None:
                        orphan_reason = _after_state_fault(action)
                    elif sets_value(action.action_type) and any(
                        channel_changed(
                            snapshot,
                            generation[snapshot["column_name"]].measurement_type_id,
                            generation[snapshot["column_name"]].unit,
                        )
                        for snapshot in snapshots
                    ):
                        snapshots = None
                        orphan_reason = OrphanReason.CHANNEL_CHANGED
                else:
                    orphan_reason = OrphanReason.TARGET_MISSING
            clear_source_overrides(db, action=action, data_source_id=data_source.id)
            if snapshots is not None:
                write_point_overrides(db, action=action, snapshots=snapshots)

        record_replay_outcome(db, action=action, job=job, orphan_reason=orphan_reason)
        replayed = orphan_reason is None
        event = "curation_replayed" if replayed else "curation_orphaned"
        destination = replayed_action_ids if replayed else orphaned_action_ids
        destination.append(str(action.id))
        stage_required_audit(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.CURATION_ACTION,
            target_id=str(action.id),
            before={"status": action.status},
            after={
                "event": event,
                "curation_action_id": str(action.id),
                "ingestion_job_id": str(job.id),
                "orphan_reason": orphan_reason,
                "rejected_identity": rejected_identity,
            },
            workspace_id=data_source.workspace_id,
            idempotency_key=_replay_event_key(job, event, action),
        )

    db.flush()
    return {
        "replayed_action_ids": replayed_action_ids,
        "orphaned_action_ids": orphaned_action_ids,
    }


def _generation_columns(
    db: Session, job: IngestionJob, actions: Sequence[CurationAction], source_id: str
) -> dict[str, _GenerationColumn]:
    """Read row indices only for columns with cell-level corrections on this source."""
    points: set[str] = set()
    remaps: set[str] = set()
    for action in actions:
        identities = cast(list[TargetIdentity], action.target_identity or [])
        if action.action_type == "remap_metric":
            for identity in identities:
                name = identity.get("column_name")
                if identity.get("data_source_id") == source_id and isinstance(name, str):
                    remaps.add(name)
        else:
            for identity in _source_targets(identities, data_source_id=source_id):
                primary = identity.get("primary")
                name = primary.get("column_name") if isinstance(primary, Mapping) else None
                if isinstance(name, str):
                    points.add(name)
    columns: dict[str, _GenerationColumn] = {}
    for column_name, row_index, measurement_type_id, unit in db.execute(
        select(
            MeasurementChannel.column_name,
            case((MeasurementChannel.column_name.in_(points), MeasurementChannel.row_index)),
            MeasurementChannel.measurement_type_id,
            CHANNEL_UNIT_SYMBOL,
        )
        .outerjoin(Unit, Unit.id == MeasurementChannel.unit_id)
        .where(
            MeasurementChannel.ingestion_job_id == job.id,
            MeasurementChannel.column_name.in_(points | remaps),
        )
    ):
        if measurement_type_id is None:
            continue
        held = columns.get(column_name)
        rows = frozenset(row_index or ()) | (held.rows if held else frozenset())
        columns[column_name] = _GenerationColumn(rows, measurement_type_id, unit)
    return columns


def _source_targets(
    identities: Sequence[TargetIdentity],
    *,
    data_source_id: str,
) -> list[TargetIdentity]:
    """Return the measurement identities that name the source, or name none."""
    targets = []
    for identity in identities:
        if identity.get("kind") != "measurement":
            continue
        primary = identity.get("primary")
        identity_source_id = primary.get("data_source_id") if isinstance(primary, Mapping) else None
        if identity_source_id is None or identity_source_id == data_source_id:
            targets.append(identity)
    return targets


def _after_snapshots(
    action: CurationAction, cells: Sequence[SourceCell]
) -> list[MeasurementSnapshot] | None:
    """Return the action's after-state of each cell, or None where one cannot be replayed."""
    recorded = (action.after_state or {}).get("measurements")
    if not isinstance(recorded, list):
        return None
    by_cell = {
        (snapshot.get("data_source_id"), snapshot.get("column_name"), snapshot.get("row_index")): (
            snapshot
        )
        for snapshot in recorded
        if isinstance(snapshot, Mapping)
    }
    snapshots = [
        by_cell.get((str(cell.data_source_id), cell.column_name, cell.row_index)) for cell in cells
    ]
    if not all(
        snapshot is not None and isinstance(snapshot.get("quality"), str) for snapshot in snapshots
    ):
        return None
    return cast(list[MeasurementSnapshot], snapshots)


def _after_state_fault(action: CurationAction) -> OrphanReason:
    """Name why the action's after-state cannot be replayed onto its cells.

    An action recorded before points were addressed by source cell keys each snapshot by
    the id of a row that no longer exists.
    """
    recorded = (action.after_state or {}).get("measurements")
    if isinstance(recorded, list) and any(
        isinstance(snapshot, Mapping) and "row_index" not in snapshot for snapshot in recorded
    ):
        return OrphanReason.AFTER_STATE_NAMES_NO_CELL
    return OrphanReason.AFTER_STATE_INCOMPLETE


def _column_target_exists(
    identities: Sequence[TargetIdentity],
    data_source_id: str,
    generation: Mapping[str, _GenerationColumn],
) -> bool:
    if len(identities) != 1:
        return False
    identity = identities[0]
    return (
        identity.get("kind") == "column"
        and identity.get("data_source_id") == data_source_id
        and identity.get("column_name") in generation
    )


def _replay_event_key(
    job: IngestionJob,
    event: str,
    action: CurationAction,
) -> str:
    return f"{job.id}:{job.job_attempt or 0}:{event}:{action.id}"
