"""Review a file against its last confirmed events, then publish the reviewed changes."""

from collections import defaultdict, deque
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import payload_digest, sha256_hex
from app.core.elapsed import project_instant
from app.core.layout_profile import EventRow, LayoutRefusal, event_table
from app.core.strict_timestamp import ParsedTimestamp
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, ProcessPhase, Run, RunEvent, Sample, TargetType
from app.models.run_events import EventKind, event_kind_from_label
from app.schemas.event_import import (
    EventChange,
    EventConfirmation,
    EventFile,
    EventPreview,
    EventSource,
    EventValue,
    SkippedEvent,
)
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import person_origin
from app.services.run_data_revisions import bump_run_data_revisions

_ANCHORS = {
    "inoculation",
    "feed_start",
    "induction",
    "production_start",
    "partial_harvest",
    "final_harvest",
}


def _invalid(message: str) -> Refusal:
    return Refusal(RefusalKind.INVALID, "event_file_invalid", message=message)


def _old_value(event: RunEvent) -> EventValue:
    return EventValue(
        label=event.event_type,
        kind=event.event_kind,
        raw=event.event_ts_raw or "",
        instant=event.event_ts_utc,
        timezone=event.timezone,
        source=EventSource.model_validate(event.import_source),
    )


def _match(previous: list[RunEvent], incoming: list[tuple[Run, EventValue]]) -> dict[int, RunEvent]:
    """Reserve exact occurrences first so insertions cannot take a later event's ID."""
    remaining = {event.id: event for event in previous}
    matches = {}
    for by in ("exact", "label", "row"):

        def key(run_id: UUID, value: EventValue, field: str = by) -> tuple[object, ...]:
            if field == "exact":
                return run_id, value.label, value.instant, value.source.hours
            return run_id, value.label if field == "label" else value.source.row

        lookup = defaultdict(deque)
        for event in remaining.values():
            lookup[key(event.run_id, _old_value(event))].append(event)
        for i, (run, value) in enumerate(incoming):
            if i not in matches and (queue := lookup.get(key(run.id, value))):
                event = queue.popleft()
                matches[i] = remaining.pop(event.id)
    return matches


def _changes(
    db: Session,
    runs: dict[UUID, Run],
    previous: list[RunEvent],
    incoming: list[tuple[Run, EventValue]],
    preview: EventPreview,
) -> None:
    matches = _match(previous, incoming)
    matched = set(matches.values())
    referenced = set(
        db.scalars(
            select(Sample.run_event_id).where(
                Sample.run_id.in_(runs), Sample.run_event_id.is_not(None)
            )
        )
    )
    for start, end in db.execute(
        select(ProcessPhase.start_event_id, ProcessPhase.end_event_id).where(
            ProcessPhase.run_id.in_(runs)
        )
    ):
        referenced.update((start, end))

    def add(run: Run, event: RunEvent | None, after: EventValue | None) -> None:
        before = _old_value(event) if event is not None else None
        keep = None
        if before is None:
            action = "new"
        elif after is None:
            action = "gone"
            if preview.skipped:
                keep = "Kept because some rows were skipped"
        else:
            # A new workbook hash alone does not change a row or its original evidence.
            exclude = {"source": {"sha256"}}
            same = before.model_dump(exclude=exclude) == after.model_dump(exclude=exclude)
            action = "unchanged" if same else "changed"
        if before and before.source.edited:
            keep = "Kept manual edit"
        elif event is not None and event.id in referenced and action != "unchanged":
            keep = "Kept link to a phase or sample"
        preview.changes.append(
            EventChange(
                run_id=run.id,
                run_name=run.name,
                event_id=event.id if event is not None else None,
                action=action,
                before=before,
                after=after,
                keep=keep,
                affects_calculations=not keep
                and action != "unchanged"
                and any(v.kind in _ANCHORS for v in (before, after) if v),
            )
        )

    for i, (run, value) in enumerate(incoming):
        add(run, matches.get(i), value)
    for event in previous:
        if event not in matched:
            add(runs[event.run_id], event, None)


def _review(
    db: Session,
    workspace_id: UUID,
    run_id: UUID,
    file: EventFile,
    rows: list[EventRow],
    preview: EventPreview,
    *,
    lock: bool,
) -> str:
    assert file.columns
    multiple = file.columns.run is not None
    source = RunEvent.import_source
    same = select(RunEvent).where(
        source["filename"].as_string() == file.filename,
        source["sheet"].as_string() == file.sheet,
        source["multiple"].as_boolean() == multiple,
    )
    target = Run.id == run_id
    if multiple:
        names = {r.run for r in rows if r.run is not None and len(r.run) <= 255}
        target = target | Run.name.in_(names) | Run.id.in_(same.with_only_columns(RunEvent.run_id))
    query = select(Run).where(Run.workspace_id == workspace_id, target).order_by(Run.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    runs = {run.id: run for run in db.scalars(query)}
    by_name = defaultdict(list)
    for run in runs.values():
        by_name[run.name].append(run)
    previous = list(
        db.scalars(
            same.where(RunEvent.run_id.in_(runs)).order_by(source["row"].as_integer(), RunEvent.id)
        )
    )
    kinds = list(db.scalars(select(EventKind).where(EventKind.retired_at.is_(None))))
    active = {k.code for k in kinds}
    if not set(file.kinds.values()) <= active:
        raise _invalid("Choose an active event kind for each label.")
    aliases = {
        label.casefold(): k.code
        for k in kinds
        for label in (k.label, k.code, k.code.replace("_", " "), *k.aliases)
    }
    saved = {}
    for event in previous:
        if (
            event.import_source is not None
            and not event.import_source["edited"]
            and event.event_kind in active
        ):
            saved[event.event_type] = event.event_kind
    digest = sha256_hex(file.content)
    incoming = []
    for row in rows:
        candidates = by_name[row.run] if row.run is not None else [runs[run_id]]
        if row.problem is not None or len(candidates) != 1:
            reason = (
                row.problem
                or f"Use a unique run name. Found {len(candidates)} matches for {row.run!r}."
            )
            preview.skipped.append(SkippedEvent(row=row.row, reason=reason))
            continue
        run = candidates[0]
        assert row.when is not None
        hours = instant = zone = None
        if isinstance(row.when, ParsedTimestamp):
            instant, zone = row.when.utc, row.when.timezone
        else:
            hours = row.when
            try:
                if run.origin_ts_utc:
                    instant = project_instant(hours, run.origin_ts_utc)
            except OverflowError:
                preview.skipped.append(SkippedEvent(row=row.row, reason="Time is out of range"))
                continue
        kind = file.kinds.get(
            row.label, saved.get(row.label, event_kind_from_label(row.label, aliases))
        )
        preview.kinds[row.label] = kind
        location = EventSource(
            filename=file.filename,
            sheet=file.sheet,
            row=row.row,
            sha256=digest,
            multiple=multiple,
            hours=hours,
        )
        incoming.append(
            (
                run,
                EventValue(
                    label=row.label,
                    kind=kind,
                    raw=row.raw,
                    instant=instant,
                    timezone=zone,
                    source=location,
                ),
            )
        )
    _changes(db, runs, previous, incoming, preview)
    return payload_digest(
        {
            "file": digest,
            "preview": preview.model_dump(mode="json"),
            "runs": {str(run.id): run.data_revision for run in runs.values()},
        }
    )


def preview_events(
    db: Session, workspace_id: UUID, run_id: UUID, file: EventFile, *, lock: bool = False
) -> EventPreview:
    workbook = file.filename.lower().endswith(".xlsx")
    if (not workbook and file.sheet is not None) or (
        workbook and file.columns and file.sheet is None
    ):
        raise _invalid("Select a sheet for Excel only.")
    try:
        table = event_table(file.content, file.sheet, file.header_row, workbook=workbook)
        preview = EventPreview(sheets=table.sheets, header=table.header)
        if not file.columns:
            return preview
        rows = table.read(file.content, file.columns, file.timezone)
    except LayoutRefusal as exc:
        raise _invalid(str(exc)) from exc
    digest = _review(db, workspace_id, run_id, file, rows, preview, lock=lock)
    return preview.model_copy(update={"digest": digest})


def apply_events(
    db: Session, context: CommandContext, run_id: UUID, file: EventConfirmation
) -> CommandResult:
    preview = preview_events(db, context.workspace_id, run_id, file, lock=True)
    if preview.digest != file.digest:
        raise Refusal(
            RefusalKind.CONFLICT,
            "event_preview_changed",
            message="Events changed. Preview the file again.",
        )
    touched = set()
    changes = [c for c in preview.changes if c.keep is None and c.action != "unchanged"]
    ids = [c.event_id for c in changes if c.event_id is not None]
    existing = {e.id: e for e in db.scalars(select(RunEvent).where(RunEvent.id.in_(ids)))}
    for change in changes:
        touched.add(change.run_id)
        event = (
            existing[change.event_id]
            if change.event_id
            else RunEvent(id=uuid4(), run_id=change.run_id, created_by=context.audit.actor_name)
        )
        value = change.after
        if value:
            action = AuditAction.UPDATE if change.before else AuditAction.CREATE
            event.event_type = value.label
            event.event_kind = value.kind
            event.kind_origin = person_origin(context)
            event.event_ts_utc = value.instant
            event.event_ts_raw = value.raw
            event.timezone = value.timezone
            event.time_source = "projected" if value.source.hours is not None else "export"
            event.import_source = value.source.model_dump(mode="json")
            db.add(event)
        else:
            action = AuditAction.DELETE
            db.delete(event)
        stage_required_audit(
            db,
            ctx=context.audit,
            action=action,
            target_type=TargetType.RUN_EVENT,
            target_id=str(event.id),
            workspace_id=context.workspace_id,
            before=change.before.model_dump(mode="json") if change.before else None,
            after=value.model_dump(mode="json") if value else None,
        )
    db.flush()
    revisions = bump_run_data_revisions(db, workspace_id=context.workspace_id, run_ids=touched)
    revision = next(
        (r.data_revision for r in revisions if r.run_id == run_id),
        db.get_one(Run, run_id).data_revision,
    )
    return CommandResult(
        status_code=200,
        result_kind="run",
        result_id=run_id,
        record_revision=revision,
        context_revision=None,
    )
