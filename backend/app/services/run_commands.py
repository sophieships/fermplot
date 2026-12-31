"""Run lifecycle, event and phase commands, staged for the scoped command runner."""

from collections.abc import Collection, Mapping
from datetime import datetime
from typing import TypedDict
from uuid import UUID

from sqlalchemy.orm import Session

from app.auth import assert_record_revision, workspace_not_found
from app.core.clock import utc_now
from app.core.run_event_limits import TRIGGER_EVENT_KINDS
from app.core.run_status import (
    ARCHIVED_RUN_STATUS,
    RUN_ARCHIVED,
    RUN_STATUS,
    RunStatusActor,
)
from app.core.state_machine import MoveRefused
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditAction, Organism, ProcessPhase, Run, RunEvent, TargetType
from app.models.run_events import EventKind, OperationMode
from app.schemas.audit import CHANGE_REASON_FIELDS
from app.schemas.run_facts import RunEventUpdate, RunOperationModeUpdate
from app.schemas.runs import ProcessPhaseCreate, ProcessPhaseUpdate, RunEventCreate, RunUpdate
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_frame_hours import hours_on_origin
from app.services.run_status_moves import move_run_status
from app.services.run_temporal_boundaries import declare_run_origin, phase_audit_payload

# Fields the server sets in response to a patched one, which the patch schema
# therefore does not name but the audit snapshot still has to carry.
RUN_AUDIT_SERVER_FIELDS = ("origin_kind",)


def run_audit_payload(run: Run) -> dict[str, object]:
    """Return the patchable run fields and derived audit fields."""
    # Keyed on the patch schema so a newly patchable field cannot fall out of the audit
    # snapshot, plus the fields the server derives from one.
    patch_fields = (
        field_name
        for field_name in RunUpdate.model_fields
        if field_name not in CHANGE_REASON_FIELDS
    )
    return {
        field_name: getattr(run, field_name)
        for field_name in (*patch_fields, *RUN_AUDIT_SERVER_FIELDS)
    }


def visible_run(db: Session, workspace_id: UUID, run_id: UUID) -> Run:
    """Return the run inside the workspace, or the generic not-found refusal."""
    run = db.query(Run).filter(Run.workspace_id == workspace_id, Run.id == run_id).first()
    if run is None:
        raise workspace_not_found()
    return run


def locked_run(db: Session, context: CommandContext, run_id: UUID) -> Run:
    """Return the run inside the command's workspace locked ``FOR UPDATE``, or not found."""
    run = (
        db.query(Run)
        .filter(Run.workspace_id == context.workspace_id, Run.id == run_id)
        .with_for_update()
        .first()
    )
    if run is None:
        raise workspace_not_found()
    return run


def _run_result(run: Run, *, status_code: int = 200) -> CommandResult:
    return CommandResult(
        status_code=status_code,
        result_kind="run",
        result_id=run.id,
        record_revision=run.data_revision,
        context_revision=None,
    )


def _move_status(db: Session, run: Run, target: str) -> None:
    source = run.status
    if source == target:
        return
    if move_run_status(db, run, source=source, target=target, actor=RunStatusActor.COMMAND) is None:
        raise MoveRefused(RUN_STATUS, source, target)


def _bump(db: Session, run: Run) -> int:
    (revision,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
    return revision.data_revision


def refuse_organism(db: Session, run: Run, updates: Mapping[str, object]) -> None:
    code = updates.get("organism_code", run.organism_code)
    if code is not None and code != run.organism_code:
        organism = db.get(Organism, code)
        if organism is None:
            raise Refusal(
                RefusalKind.INVALID,
                "organism_unknown",
                message=f"No organism has the code {code}.",
                organism_code=code,
            )
        if not organism.is_active:
            raise Refusal(
                RefusalKind.INVALID,
                "organism_inactive",
                message=f"The organism {code} is inactive and cannot be newly chosen.",
                organism_code=code,
            )
    if code is None and updates.get("strain", run.strain) is not None:
        raise Refusal(
            RefusalKind.INVALID,
            "run_strain_without_organism",
            message="A strain needs an organism.",
        )


def _declared_organism(run: Run) -> tuple[str | None, str | None]:
    return run.organism_code, run.strain


def update_run(
    db: Session, context: CommandContext, run_id: UUID, update: RunUpdate
) -> CommandResult:
    """Edit run details, restore an archived run, or declare its time origin or organism.

    Archiving is its own command, so no status here can archive.

    Raises:
        MoveRefused: The status move is not allowed for commands in ``RUN_STATUS``, or a
            restore to ``completed`` of a run with no stored channel or assay result.
        Refusal: The organism is unknown or inactive, or the strain has no organism.
    """
    run = locked_run(db, context, run_id)
    before = run_audit_payload(run)
    organism_before = _declared_organism(run)
    updates = update.model_dump(exclude_unset=True, exclude=set(CHANGE_REASON_FIELDS))
    refuse_organism(db, run, updates)
    status = updates.pop("status", None)
    if status is not None:
        _move_status(db, run, status)
    declared_origin = updates.pop("origin_ts_utc", None)
    origin_result = (
        None if declared_origin is None else declare_run_origin(db, run, declared_origin)
    )
    # Rows can leave their frame without the origin moving, so the revision has to
    # follow the rows as well as the columns.
    origin_published = origin_result is not None and (
        origin_result.changed or origin_result.rows_rebased > 0
    )
    for field_name, value in updates.items():
        setattr(run, field_name, value)
    after = run_audit_payload(run)
    if after == before and not origin_published:
        # No state change, so no audit row: before == after would claim a mutation that
        # never ran. The receipt alone records that the command was accepted.
        return _run_result(run)
    db.flush()
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        before=before,
        after=after,
        workspace_id=run.workspace_id,
    )
    if origin_published or _declared_organism(run) != organism_before:
        _bump(db, run)
        db.refresh(run)
    return _run_result(run)


def archive_run(
    db: Session, context: CommandContext, run_id: UUID, reason: str | None
) -> CommandResult:
    """Archive a run. Nothing is hard-deleted, so the run stays restorable."""
    run = locked_run(db, context, run_id)
    if RUN_ARCHIVED.holds(run.status):
        return _run_result(run)
    # `archive_reason` on both sides so before and after have the same shape.
    before = {**run_audit_payload(run), "archive_reason": None}
    _move_status(db, run, ARCHIVED_RUN_STATUS)
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.DELETE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        before=before,
        after={**run_audit_payload(run), "archive_reason": reason},
        workspace_id=run.workspace_id,
    )
    return _run_result(run)


def create_run_event(
    db: Session, context: CommandContext, run_id: UUID, event: RunEventCreate
) -> CommandResult:
    """Record a plotted event on the run and publish a new data revision."""
    run = locked_run(db, context, run_id)
    db_event = RunEvent(
        run_id=run.id,
        event_type=event.event_type,
        event_ts_utc=event.event_ts_utc,
        event_ts_raw=event.event_ts_raw,
        time_source=event.time_source,
        timezone=event.timezone,
        description=event.description,
        event_metadata=event.metadata,
        created_by=context.audit.actor_name,
    )
    db.add(db_event)
    db.flush()
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.RUN_EVENT,
        target_id=str(db_event.id),
        after={
            "run_id": str(run.id),
            "event_type": event.event_type,
            "event_kind": db_event.event_kind,
            "kind_origin": db_event.kind_origin,
            "event_ts_utc": str(event.event_ts_utc) if event.event_ts_utc else None,
        },
        workspace_id=run.workspace_id,
    )
    return CommandResult(
        status_code=201,
        result_kind="run_event",
        result_id=db_event.id,
        record_revision=_bump(db, run),
        context_revision=None,
    )


INVALID_PROCESS_PHASE = "invalid_process_phase"


class _PhaseInterval(TypedDict):
    start_event_id: UUID | None
    start_ts_utc: datetime | None
    end_ts_utc: datetime | None
    start_time_hours: float | None
    end_time_hours: float | None


class InvalidProcessPhase(Refusal):
    """A process phase names an event of another run or an interval it cannot have."""

    def __init__(self, message: str) -> None:
        super().__init__(RefusalKind.INVALID, INVALID_PROCESS_PHASE, message=message)


def process_phase_or_404(db: Session, run_id: UUID, phase_id: UUID) -> ProcessPhase:
    """Return the phase of this run, or 404."""
    phase = db.get(ProcessPhase, phase_id)
    if phase is None or phase.run_id != run_id:
        raise NotVisible()
    return phase


def _validate_phase_event(
    db: Session, run_id: UUID, event_id: UUID | None, field_name: str
) -> None:
    if event_id is None:
        return
    event = db.query(RunEvent).filter(RunEvent.id == event_id, RunEvent.run_id == run_id).first()
    if event is None:
        raise InvalidProcessPhase(f"{field_name} not found")


def _validate_phase_interval(
    *,
    start_event_id: UUID | None,
    start_ts_utc: datetime | None,
    end_ts_utc: datetime | None,
    start_time_hours: float | None,
    end_time_hours: float | None,
) -> None:
    if start_event_id is None and start_ts_utc is None and start_time_hours is None:
        raise InvalidProcessPhase(
            "process phase requires start_event_id, start_ts_utc, or start_time_hours"
        )
    if start_ts_utc is not None and end_ts_utc is not None and end_ts_utc < start_ts_utc:
        raise InvalidProcessPhase("end_ts_utc must be greater than or equal to start_ts_utc")
    if (
        start_time_hours is not None
        and end_time_hours is not None
        and end_time_hours < start_time_hours
    ):
        raise InvalidProcessPhase(
            "end_time_hours must be greater than or equal to start_time_hours"
        )


def _place_phase_interval(
    origin: datetime | None, interval: _PhaseInterval, sent: Collection[str]
) -> None:
    """Place each bound the request sent on the run origin, then check the interval.

    A sent bound with a timestamp on a run with an origin takes the hours of that
    timestamp; every other bound keeps the hours the interval holds.

    Raises:
        ElapsedHoursDisagree: A sent bound's hours disagree with its timestamp.
        InvalidProcessPhase: The placed interval has no start or runs backwards.
    """
    for ts_field, hours_field in (
        ("start_ts_utc", "start_time_hours"),
        ("end_ts_utc", "end_time_hours"),
    ):
        if ts_field not in sent and hours_field not in sent:
            continue
        supplied = interval[hours_field] if hours_field in sent else None
        derived = hours_on_origin(hours_field, interval[ts_field], origin, supplied)
        if derived is not None:
            interval[hours_field] = derived
    _validate_phase_interval(**interval)


def create_run_phase(
    db: Session, context: CommandContext, run_id: UUID, phase: ProcessPhaseCreate
) -> CommandResult:
    """Create a process phase interval on the run and publish a new data revision."""
    run = locked_run(db, context, run_id)
    _validate_phase_event(db, run.id, phase.start_event_id, "start_event_id")
    _validate_phase_event(db, run.id, phase.end_event_id, "end_event_id")
    interval = _PhaseInterval(
        start_event_id=phase.start_event_id,
        start_ts_utc=phase.start_ts_utc,
        end_ts_utc=phase.end_ts_utc,
        start_time_hours=phase.start_time_hours,
        end_time_hours=phase.end_time_hours,
    )
    _place_phase_interval(run.origin_ts_utc, interval, interval)
    db_phase = ProcessPhase(
        run_id=run.id,
        phase_type=phase.phase_type,
        start_event_id=phase.start_event_id,
        end_event_id=phase.end_event_id,
        start_ts_utc=phase.start_ts_utc,
        end_ts_utc=phase.end_ts_utc,
        start_time_hours=interval["start_time_hours"],
        end_time_hours=interval["end_time_hours"],
        description=phase.description,
        phase_metadata=phase.metadata,
    )
    db.add(db_phase)
    db.flush()
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.PROCESS_PHASE,
        target_id=str(db_phase.id),
        after=phase_audit_payload(db_phase),
        workspace_id=run.workspace_id,
    )
    return CommandResult(
        status_code=201,
        result_kind="process_phase",
        result_id=db_phase.id,
        record_revision=_bump(db, run),
        context_revision=None,
    )


def update_run_phase(
    db: Session,
    context: CommandContext,
    run_id: UUID,
    phase_id: UUID,
    phase_update: ProcessPhaseUpdate,
) -> CommandResult:
    """Update a process phase; the run's revision moves only when a plotted field changed."""
    run = locked_run(db, context, run_id)
    phase = process_phase_or_404(db, run.id, phase_id)
    before = phase_audit_payload(phase)
    updates = phase_update.model_dump(exclude_unset=True, exclude=set(CHANGE_REASON_FIELDS))
    if "metadata" in updates:
        updates["phase_metadata"] = updates.pop("metadata")
    if "start_event_id" in updates:
        _validate_phase_event(db, run.id, updates["start_event_id"], "start_event_id")
    if "end_event_id" in updates:
        _validate_phase_event(db, run.id, updates["end_event_id"], "end_event_id")
    candidate = _PhaseInterval(
        start_event_id=updates.get("start_event_id", phase.start_event_id),
        start_ts_utc=updates.get("start_ts_utc", phase.start_ts_utc),
        end_ts_utc=updates.get("end_ts_utc", phase.end_ts_utc),
        start_time_hours=updates.get("start_time_hours", phase.start_time_hours),
        end_time_hours=updates.get("end_time_hours", phase.end_time_hours),
    )
    _place_phase_interval(run.origin_ts_utc, candidate, updates)
    updates.update(candidate)
    for field_name, value in updates.items():
        setattr(phase, field_name, value)
    db.flush()
    after = phase_audit_payload(phase)
    data_revision = run.data_revision
    if before != after:
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.PROCESS_PHASE,
            target_id=str(phase.id),
            before=before,
            after=after,
            workspace_id=run.workspace_id,
        )
        data_revision = _bump(db, run)
    return CommandResult(
        status_code=200,
        result_kind="process_phase",
        result_id=phase.id,
        record_revision=data_revision,
        context_revision=None,
    )


def _event_for_run(db: Session, run_id: UUID, event_id: UUID) -> RunEvent:
    event = db.get(RunEvent, event_id)
    if event is None or event.run_id != run_id:
        raise workspace_not_found()
    return event


def visible_event(db: Session, workspace_id: UUID, run_id: UUID, *, event_id: UUID) -> RunEvent:
    """Return an event of the visible run, or the generic not-found refusal."""
    visible_run(db, workspace_id, run_id)
    return _event_for_run(db, run_id, event_id)


def require_active_code(
    db: Session, model: type[EventKind] | type[OperationMode], code: str, refusal: str
) -> None:
    row = db.get(model, code, with_for_update={"read": True})
    if row is None or row.retired_at is not None:
        raise Refusal(RefusalKind.INVALID, refusal, code_value=code)


def person_origin(context: CommandContext) -> dict[str, str]:
    return {
        "kind": "person",
        "actor": context.audit.actor_name,
        "principal_id": str(context.actor.id),
        "at": utc_now().isoformat(),
    }


def declare_event_kind(
    db: Session, context: CommandContext, run_id: UUID, event_id: UUID, update: RunEventUpdate
) -> CommandResult:
    """Set an event's kind and trigger and publish its revised run data."""
    run = locked_run(db, context, run_id)
    event = _event_for_run(db, run.id, event_id)
    assert_record_revision("run", run.id, run.data_revision, context.request.precondition)
    require_active_code(db, EventKind, update.event_kind, "event_kind_unavailable")
    if update.trigger is not None and update.event_kind not in TRIGGER_EVENT_KINDS:
        raise Refusal(RefusalKind.INVALID, "event_trigger_not_allowed")

    before = {
        "event_kind": event.event_kind,
        "trigger": event.trigger,
        "kind_origin": event.kind_origin,
    }
    after = update.model_dump(mode="json", exclude=set(CHANGE_REASON_FIELDS))
    after["kind_origin"] = event.kind_origin
    revision = run.data_revision
    if before != after or event.kind_origin["kind"] != "person":
        after["kind_origin"] = person_origin(context)
        if event.import_source is not None:
            event.import_source = {**event.import_source, "edited": True}
        event.event_kind = update.event_kind
        event.trigger = after["trigger"]
        event.kind_origin = after["kind_origin"]
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN_EVENT,
            target_id=str(event.id),
            before=before,
            after=after,
            workspace_id=run.workspace_id,
        )
        revision = _bump(db, run)
    return CommandResult(
        status_code=200,
        result_kind="run_event",
        result_id=event.id,
        record_revision=revision,
        context_revision=None,
    )


def declare_operation_mode(
    db: Session, context: CommandContext, run_id: UUID, update: RunOperationModeUpdate
) -> CommandResult:
    """Set or clear the run's operation mode and record the person who did so."""
    run = locked_run(db, context, run_id)
    assert_record_revision("run", run.id, run.data_revision, context.request.precondition)
    mode = update.operation_mode
    if mode is not None:
        require_active_code(db, OperationMode, mode, "operation_mode_unavailable")
    before = {
        "operation_mode": run.operation_mode,
        "operation_mode_origin": run.operation_mode_origin,
    }
    if mode != run.operation_mode or (run.operation_mode_origin or {}).get("kind") != "person":
        run.operation_mode = mode
        run.operation_mode_origin = person_origin(context)
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            before=before,
            after={"operation_mode": mode, "operation_mode_origin": run.operation_mode_origin},
            workspace_id=run.workspace_id,
        )
        db.flush()
        _bump(db, run)
        db.refresh(run)
    return _run_result(run)
