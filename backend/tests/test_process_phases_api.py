"""Process phase commands stage phases and audit without committing; event anchor helpers."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.endpoints import runs
from app.kernel.refusals import Refusal
from app.models.domain import ProcessPhase, Run, RunEvent
from app.schemas.runs import ProcessPhaseCreate, ProcessPhaseUpdate
from app.services import run_commands
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.event_anchors import resolve_event_anchor_alignment_inputs
from app.services.run_data_revisions import RunDataRevision
from tests.db_doubles import FakeQuery


class FakePhaseDB:
    """Small DB double for process phase endpoint tests."""

    def __init__(self, run, events=None, phases=None):
        self.run = run
        self.events = {event.id: event for event in events or []}
        self.phases = list(phases or [])
        self.committed = False

    def get(self, model, object_id):
        if model is Run and object_id == self.run.id:
            return self.run
        if model is RunEvent:
            return self.events.get(object_id)
        if model is ProcessPhase:
            return next((phase for phase in self.phases if phase.id == object_id), None)
        return None

    def query(self, model):
        if model is Run:
            return FakeQuery([self.run])
        if model is ProcessPhase:
            return FakeQuery(self.phases)
        if model is RunEvent:
            return FakeQuery(
                [event for event in self.events.values() if event.run_id == self.run.id]
            )
        return FakeQuery([])

    def add(self, value):
        if isinstance(value, ProcessPhase) and value not in self.phases:
            self.phases.append(value)

    def flush(self):
        now = datetime.now(timezone.utc)
        for phase in self.phases:
            if phase.id is None:
                phase.id = uuid4()
            if phase.created_at is None:
                phase.created_at = now
            if phase.updated_at is None:
                phase.updated_at = now

    def commit(self):
        self.committed = True


def _run():
    return SimpleNamespace(id=uuid4(), workspace_id=uuid4(), name="Run A", data_revision=0)


def _fake_bump(run):
    def bump(db, *, workspace_id, run_ids):
        run.data_revision += 1
        return (RunDataRevision(run_id=list(run_ids)[0], data_revision=run.data_revision),)

    return bump


def _context(run, actor, http_request, path):
    return CommandContext(
        receipt_id=uuid4(),
        workspace_id=run.workspace_id,
        actor=actor,
        audit=AuditContext.from_request(http_request(path=path), actor),
        request=CommandRequest(operation="run.phase", idempotency_key="k" * 8, path={}, body={}),
    )


def _event(run_id, event_type="induction", event_ts_utc=None):
    return SimpleNamespace(
        id=uuid4(),
        run_id=run_id,
        event_type=event_type,
        event_ts_utc=event_ts_utc or datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
    )


def test_create_run_phase_accepts_event_and_time_anchors(monkeypatch, principal_factory, http_request):
    run = _run()
    start_event = _event(run.id, event_type="feed_start")
    db = FakePhaseDB(run, events=[start_event])
    audit_calls = []
    monkeypatch.setattr(
        run_commands, "stage_required_audit", lambda *args, **kwargs: audit_calls.append(kwargs)
    )
    monkeypatch.setattr(run_commands, "bump_run_data_revisions", _fake_bump(run))
    actor = principal_factory("technician", workspace_id=run.workspace_id)

    result = run_commands.create_run_phase(
        db,
        _context(run, actor, http_request, f"/api/runs/{run.id}/phases"),
        run.id,
        ProcessPhaseCreate(
            phase_type="Feed",
            start_event_id=start_event.id,
            start_time_hours=12.0,
            end_time_hours=36.0,
            metadata={"feed": "glucose"},
        ),
    )

    (phase,) = db.phases
    assert phase.phase_type == "feed"
    assert phase.start_event_id == start_event.id
    assert phase.start_time_hours == 12.0
    assert phase.phase_metadata == {"feed": "glucose"}
    assert (result.status_code, result.result_kind, result.result_id) == (201, "process_phase", phase.id)
    assert result.record_revision == 1
    assert db.committed is False
    assert audit_calls[0]["target_type"] == "process_phase"


def test_list_run_phases_returns_intervals_in_run_scope(principal_factory, http_request):
    run = _run()
    now = datetime.now(timezone.utc)
    phase = ProcessPhase(
        id=uuid4(),
        run_id=run.id,
        phase_type="production",
        start_ts_utc=now,
        end_ts_utc=now + timedelta(hours=8),
        created_at=now,
        updated_at=now,
    )
    db = FakePhaseDB(run, phases=[phase])

    result = runs.list_run_phases(
        request=http_request(path=f"/api/runs/{run.id}/phases"),
        run_id=run.id,
        actor=principal_factory("viewer", workspace_id=run.workspace_id),
        db=db,
    )

    assert result.run_id == str(run.id)
    assert result.total == 1
    assert result.phases[0].phase_type == "production"


@pytest.mark.parametrize("event_exists", (True, False))
def test_update_run_phase_hides_foreign_event_existence(
    monkeypatch,
    event_exists,
    principal_factory,
    http_request,
):
    run = _run()
    other_run_id = uuid4()
    event = _event(other_run_id)
    now = datetime.now(timezone.utc)
    phase = ProcessPhase(
        id=uuid4(),
        run_id=run.id,
        phase_type="batch",
        start_time_hours=0.0,
        created_at=now,
        updated_at=now,
    )
    db = FakePhaseDB(run, events=[event] if event_exists else [], phases=[phase])
    monkeypatch.setattr(run_commands, "stage_required_audit", lambda *args, **kwargs: None)
    actor = principal_factory("technician", workspace_id=run.workspace_id)

    with pytest.raises(Refusal) as exc_info:
        run_commands.update_run_phase(
            db,
            _context(run, actor, http_request, f"/api/runs/{run.id}/phases/{phase.id}"),
            run.id,
            phase.id,
            ProcessPhaseUpdate(start_event_id=event.id),
        )

    assert exc_info.value.status == 422
    assert exc_info.value.detail == {
        "code": "invalid_process_phase",
        "message": "start_event_id not found",
    }


def test_update_run_phase_audits_description_and_metadata(monkeypatch, principal_factory, http_request):
    run = _run()
    now = datetime.now(timezone.utc)
    phase = ProcessPhase(
        id=uuid4(),
        run_id=run.id,
        phase_type="production",
        start_time_hours=24.0,
        description="old note",
        phase_metadata={"operator": "a"},
        created_at=now,
        updated_at=now,
    )
    db = FakePhaseDB(run, phases=[phase])
    audit_calls = []
    monkeypatch.setattr(
        run_commands, "stage_required_audit", lambda *args, **kwargs: audit_calls.append(kwargs)
    )
    monkeypatch.setattr(run_commands, "bump_run_data_revisions", _fake_bump(run))
    actor = principal_factory("technician", workspace_id=run.workspace_id)

    result = run_commands.update_run_phase(
        db,
        _context(run, actor, http_request, f"/api/runs/{run.id}/phases/{phase.id}"),
        run.id,
        phase.id,
        ProcessPhaseUpdate(description="new note", metadata={"operator": "b"}),
    )

    assert phase.description == "new note"
    assert phase.phase_type == "production"
    assert phase.phase_metadata == {"operator": "b"}
    assert result.record_revision == 1
    assert db.committed is False
    assert audit_calls[0]["before"]["description"] == "old note"
    assert audit_calls[0]["after"]["description"] == "new note"
    assert audit_calls[0]["before"]["metadata"] == {"operator": "a"}
    assert audit_calls[0]["after"]["metadata"] == {"operator": "b"}


def test_event_anchor_helper_reports_missing_anchors_deterministically():
    run_a = str(uuid4())
    run_b = str(uuid4())
    run_c = str(uuid4())
    anchor_time = datetime.now(timezone.utc)
    events = [
        SimpleNamespace(
            id=uuid4(),
            run_id=run_c,
            event_type="induction",
            event_ts_utc=None,
            created_at=anchor_time,
        ),
        SimpleNamespace(
            id=uuid4(),
            run_id=run_a,
            event_type="induction",
            event_ts_utc=anchor_time,
            created_at=anchor_time,
        ),
    ]
    db = SimpleNamespace(query=lambda model: FakeQuery(events))

    resolved = resolve_event_anchor_alignment_inputs(
        db,
        [run_a, run_b, run_c],
        "Induction",
    )

    assert [item.run_id for item in resolved] == [run_a, run_b, run_c]
    assert [item.status for item in resolved] == [
        "found",
        "missing",
        "missing_timestamp",
    ]
    assert resolved[0].event_ts_utc == anchor_time


def test_event_anchor_helper_prefers_timestamped_anchor_over_null_timestamp():
    run_id = str(uuid4())
    anchor_time = datetime.now(timezone.utc)
    null_event = SimpleNamespace(
        id=uuid4(),
        run_id=run_id,
        event_type="Induction",
        event_ts_utc=None,
        created_at=anchor_time - timedelta(minutes=5),
    )
    timestamped_event = SimpleNamespace(
        id=uuid4(),
        run_id=run_id,
        event_type="Induction",
        event_ts_utc=anchor_time,
        created_at=anchor_time,
    )
    db = SimpleNamespace(query=lambda model: FakeQuery([null_event, timestamped_event]))

    resolved = resolve_event_anchor_alignment_inputs(db, [run_id], "induction")

    assert resolved[0].status == "found"
    assert resolved[0].event_id == str(timestamped_event.id)
    assert resolved[0].event_ts_utc == anchor_time
