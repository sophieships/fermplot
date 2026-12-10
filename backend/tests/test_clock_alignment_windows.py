"""Physical windows over an elapsed-time-only source, with and without a clock alignment."""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.main import app
from app.models.domain import DataSource, ProcessPhase, Run, RunEvent, SourceClockAlignment
from app.schemas.scientific_specs import ScientificSpecV1
from tests.retained_execution_fixtures import prepare
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("scalar_fixture", ["source_relative"], indirect=True),
]

PHASE = {"kind": "phase", "phase": {"policy": "unique_phase_type:v1", "phase_type": "capture"}}
EVENT = {"kind": "event", "event": {"policy": "unique_event_kind:v1", "event_kind": "unassigned"}}
INCOMPATIBLE = "native_time_frame_incompatible"


def _mark(fixture, stated: str) -> None:
    """Add the capture phase or event over hours 0 to 1, stated in hours or as instants."""
    with Session(fixture.engine) as db:
        origin = db.get_one(Run, fixture.run_id).origin_ts_utc
        if stated == "phase-hours":
            edges = {"start_time_hours": 0, "end_time_hours": 1}
        else:
            edges = {"start_ts_utc": origin, "end_ts_utc": origin + timedelta(hours=1)}
        db.add(
            RunEvent(
                id=uuid4(),
                run_id=fixture.run_id,
                event_type="capture",
                event_ts_utc=origin + timedelta(hours=1),
            )
            if stated == "event"
            else ProcessPhase(id=uuid4(), run_id=fixture.run_id, phase_type="capture", **edges)
        )
        db.commit()


def _set_origin(fixture, origin: str) -> None:
    values = {"origin_kind": None if origin == "none" else origin}
    if origin == "none":
        values["origin_ts_utc"] = None
    with Session(fixture.engine) as db:
        db.execute(update(Run).where(Run.id == fixture.run_id).values(**values))
        db.commit()


def _source_id(fixture):
    with Session(fixture.engine) as db:
        return db.scalar(select(DataSource.id).where(DataSource.run_id == fixture.run_id))


def _align(fixture, *, withdraw: bool = False) -> None:
    app.dependency_overrides[require_auth] = lambda: fixture.actor
    try:
        with TestClient(app) as client:
            url = f"/api/data-sources/{_source_id(fixture)}/clock-alignment"
            headers = {"Idempotency-Key": str(uuid4())}
            response = (
                client.delete(url, headers=headers)
                if withdraw
                else client.put(url, json={"kind": "run_zero"}, headers=headers)
            )
            assert response.status_code == 200, response.text
    finally:
        del app.dependency_overrides[require_auth]


def _resolve(fixture, stated: str):
    payload = fixture.spec.model_dump(mode="json")
    payload["selection"]["window"] = EVENT if stated == "event" else PHASE
    payload["calculation"] = (
        {"method": "event_value:v1", "parameters": {"selection": "exact"}}
        if stated == "event"
        else {"method": "sample_mean:v1"}
    )
    spec = ScientificSpecV1.model_validate(payload)
    prepared, _guard = prepare(SimpleNamespace(**{**vars(fixture), "spec": spec}))
    return prepared.context


def _alignment_evidence(fixture) -> dict[str, str]:
    with Session(fixture.engine) as db:
        row = db.scalars(select(SourceClockAlignment)).one()
        return {
            "id": str(row.id),
            "data_source_id": str(row.data_source_id),
            "kind": row.kind,
            "principal_id": str(row.principal_id),
            "actor_name": row.actor_name,
            "declared_at": row.declared_at.isoformat(),
        }


@pytest.mark.parametrize("stated", ["phase-hours", "phase-instants", "event"])
def test_an_unaligned_elapsed_time_source_refuses_every_physical_window(scalar_fixture, stated):
    _mark(scalar_fixture, stated)

    context = _resolve(scalar_fixture, stated)

    assert (context.window.kind, context.window.reason) == ("unresolved", INCOMPATIBLE)
    assert "clock_alignment" not in context.window.evidence
    assert context.result.value is None


@pytest.mark.parametrize("origin", ["declared", "derived", "none"])
def test_an_aligned_source_resolves_an_hours_phase_whatever_the_run_origin(scalar_fixture, origin):
    _mark(scalar_fixture, "phase-hours")
    _set_origin(scalar_fixture, origin)
    _align(scalar_fixture)

    context = _resolve(scalar_fixture, "phase-hours")

    window = context.window
    assert (window.kind, window.start_hours, window.end_hours) == ("phase", 0.0, 1.0)
    assert window.evidence["clock_alignment"] == _alignment_evidence(scalar_fixture)
    assert window.evidence["run_origin_kind"] == (None if origin == "none" else origin)
    assert context.result.value == 2


@pytest.mark.parametrize(
    ("stated", "value"), [("phase-instants", 2), ("event", 3)], ids=["phase", "event"]
)
def test_an_aligned_source_resolves_an_instant_against_a_declared_origin(
    scalar_fixture, stated, value
):
    _mark(scalar_fixture, stated)
    _align(scalar_fixture)

    context = _resolve(scalar_fixture, stated)

    window = context.window
    if stated == "event":
        assert (window.kind, window.event_hours) == ("event", 1.0)
    else:
        assert (window.kind, window.start_hours, window.end_hours) == ("phase", 0.0, 1.0)
    assert window.evidence["clock_alignment"] == _alignment_evidence(scalar_fixture)
    assert context.result.value == value


@pytest.mark.parametrize("stated", ["phase-instants", "event"])
@pytest.mark.parametrize("origin", ["derived", "none"])
def test_an_aligned_source_refuses_an_instant_without_a_declared_origin(
    scalar_fixture, stated, origin
):
    _mark(scalar_fixture, stated)
    _set_origin(scalar_fixture, origin)
    _align(scalar_fixture)

    context = _resolve(scalar_fixture, stated)

    assert (context.window.kind, context.window.reason) == ("unresolved", INCOMPATIBLE)
    assert context.window.evidence["clock_alignment"] == _alignment_evidence(scalar_fixture)
    assert context.result.value is None


def test_an_aligned_phase_whose_instant_and_hours_disagree_is_refused(scalar_fixture):
    _mark(scalar_fixture, "phase-instants")
    with Session(scalar_fixture.engine) as db:
        db.execute(update(ProcessPhase).values(start_time_hours=0.5))
        db.commit()
    _align(scalar_fixture)

    context = _resolve(scalar_fixture, "phase-instants")

    assert (context.window.kind, context.window.reason) == ("unresolved", INCOMPATIBLE)


def test_withdrawing_the_alignment_makes_a_resolved_window_refuse_again(scalar_fixture):
    _mark(scalar_fixture, "phase-hours")
    _align(scalar_fixture)
    assert _resolve(scalar_fixture, "phase-hours").window.kind == "phase"

    _align(scalar_fixture, withdraw=True)

    context = _resolve(scalar_fixture, "phase-hours")
    assert (context.window.kind, context.window.reason) == ("unresolved", INCOMPATIBLE)
    assert "clock_alignment" not in context.window.evidence
