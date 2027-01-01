"""Compare two controller exports and carry curation only across unchanged cells."""

from collections.abc import Iterator
from datetime import datetime
from math import isfinite
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import CurationAction, DataSource, IngestionJob, MeasurementChannel
from app.schemas.source_changes import ChangedReading, VersionComparison
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation_errors import CurationConflictError
from app.services.curation_target_identity import SourceCell, identity_cell


def _columns(
    db: Session, source: DataSource
) -> set[tuple[str, UUID | None, UUID | None, UUID | None]]:
    c = MeasurementChannel
    return {
        (name, metric, unit, original)
        for name, metric, unit, original in db.execute(
            select(c.column_name, c.measurement_type_id, c.unit_id, c.source_unit_id)
            .where(c.data_source_id == source.id)
            .distinct()
        )
    }


def _sample_codes(db: Session, source: DataSource) -> dict[str, str]:
    generation = select(MeasurementChannel.ingestion_job_id).where(
        MeasurementChannel.data_source_id == source.id
    )
    return (
        db.scalars(
            select(IngestionJob.step_details["parse"]["sample_codes"]).where(
                IngestionJob.id.in_(generation)
            )
        ).one()
        or {}
    )


def _points(
    db: Session, source: DataSource, column: str
) -> Iterator[tuple[datetime | float, int, float | None, int, int]]:
    for channel in db.scalars(
        select(MeasurementChannel)
        .where(
            MeasurementChannel.data_source_id == source.id, MeasurementChannel.column_name == column
        )
        .order_by(MeasurementChannel.chunk_no)
        .execution_options(yield_per=1)
    ):
        times = channel.ts_utc or channel.time_hours
        values = channel.source_value or channel.value
        for i, row in enumerate(channel.row_index):
            time = times[i]
            if time is None:
                raise Refusal(
                    RefusalKind.CONFLICT, "source_time_missing", message="A reading has no time."
                )
            value = values[i]
            yield (
                time,
                row,
                value if value is not None and isfinite(value) else None,
                channel.value_condition[i] if channel.value_condition is not None else 0,
                channel.quality[i] if channel.quality is not None else 0,
            )


def _carry(
    db: Session,
    old: DataSource,
    new: DataSource,
    matched: dict[SourceCell, SourceCell],
    audit: AuditContext | None,
) -> list[str]:
    service = CorrectionService(db, workspace_id=old.workspace_id)
    actions = db.scalars(
        select(CurationAction)
        .where(
            CurationAction.workspace_id == old.workspace_id,
            CurationAction.status == "applied",
            CurationAction.target_identity.contains([{"primary": {"data_source_id": str(old.id)}}]),
        )
        .order_by(CurationAction.created_at, CurationAction.id)
    ).all()
    skipped = []
    for action in actions:
        if action.action_type == "reverse_action":
            continue
        targets = []
        for item in action.target_identity or []:
            cell = identity_cell(item)
            if cell.data_source_id != old.id:
                continue
            if cell not in matched:
                skipped.append(f"{action.action_type} · {cell.column_name}, row {cell.row_index}")
            else:
                targets.append(matched[cell])
        if not targets or audit is None:
            continue
        reason = action.reason or "Carried from the previous export"
        if action.action_type == "add_deviation_note":
            service.add_deviation_note(targets, ctx=audit, note=action.note or "", reason=reason)
        elif action.action_type == "edit_value":
            after = (action.after_state or {})["measurements"][0]
            try:
                service.edit_value(
                    targets[0],
                    ctx=audit,
                    reason=reason,
                    value_numeric=after["value_numeric"],
                    measurement_type_id=UUID(after["measurement_type_id"]),
                    unit=after["unit"],
                )
            except CurationConflictError as exc:
                if (
                    not isinstance(exc.detail, dict)
                    or exc.detail.get("code") != "point_channel_changed"
                ):
                    raise
                original = identity_cell((action.target_identity or [])[0])
                skipped.append(
                    f"Value edit · {original.column_name}, row {original.row_index} "
                    "(metric or unit changed)"
                )
        elif action.action_type == "restore_quality":
            quality = (action.after_state or {})["measurements"][0]["quality"]
            service.restore_quality(targets, ctx=audit, reason=reason, quality=quality)
        elif action.action_type == "mark_suspect":
            service.mark_suspect(targets, ctx=audit, reason=reason)
        elif action.action_type == "mark_invalid":
            service.mark_invalid(targets, ctx=audit, reason=reason)
    return skipped


def compare_source_versions(
    db: Session, old: DataSource, new: DataSource, *, carry: AuditContext | None = None
) -> VersionComparison:
    """Compare live generations in one locked run before withdrawing either source.

    Match the source clock, never the run's shifting derived hours. Repeated elapsed
    times have no stable identity across edits and are refused. Supply an audit context
    only when staging the reviewed replacement in the caller's transaction.
    """
    columns = _columns(db, old)
    if (
        old.workspace_id != new.workspace_id
        or old.run_id != new.run_id
        or old.id == new.id
        or old.interpretation_fingerprint != new.interpretation_fingerprint
        or old.layout_fingerprint != new.layout_fingerprint
        or not columns
        or columns != _columns(db, new)
    ):
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_layout_changed",
            message="The layout, columns or units differ. Import the new file separately.",
        )
    targets = {
        identity_cell(item)
        for row in db.scalars(
            select(CurationAction.target_identity).where(
                CurationAction.workspace_id == old.workspace_id,
                CurationAction.status == "applied",
                CurationAction.target_identity.contains(
                    [{"primary": {"data_source_id": str(old.id)}}]
                ),
            )
        )
        for item in row or []
    }
    matched = {}
    same = added = missing = 0
    changed_count = 0
    changes = []
    samples = {source.id: _sample_codes(db, source) for source in (old, new)}
    for column, _, _, _ in sorted(columns, key=lambda c: c[0]):
        earlier = {}
        seen = set()
        for source in [old, new]:
            seen.clear()
            for time, row, value, condition, quality in _points(db, source, column):
                if time in seen:
                    raise Refusal(
                        RefusalKind.CONFLICT,
                        "ambiguous_version_time",
                        message=f"Several readings of {column} at {time}. Keep the files separate.",
                    )
                seen.add(time)
                key = time, samples[source.id].get(str(row))
                if source is old:
                    earlier[key] = (row, value, condition, quality)
                    continue
                prior = earlier.pop(key, None)
                if prior is None:
                    added += 1
                elif prior[1:] != (value, condition, quality):
                    changed_count += 1
                    if changed_count > 200:
                        continue
                    changes.append(
                        ChangedReading(column=column, time=str(time), old=prior[1], new=value)
                    )
                else:
                    same += 1
                    cell = SourceCell(old.id, column, prior[0])
                    if cell in targets:
                        matched[cell] = SourceCell(new.id, column, row)
        missing += len(earlier)
    return VersionComparison(
        same=same,
        added=added,
        missing=missing,
        changed_count=changed_count,
        changed=changes,
        left_behind=_carry(db, old, new, matched, carry),
    )
