"""Shared metric and run populations for scientific query and MCP API tests."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import Measurement, MeasurementType, Run, RunEvent, Unit
from app.schemas.auth import Principal, WorkspaceAccess
from tests.scientific_read_fixtures import establish_scientific_read_fixture


def _seed_metrics(db, count):
    metrics = []
    for _index in range(count):
        tag = uuid4().hex[:12]
        unit = Unit(
            id=uuid4(),
            symbol=f"sq-{tag}",
            name=f"Synthetic query unit {tag}",
            unit_type="concentration",
        )
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(),
            code=f"synthetic_query_metric_{tag}",
            name=f"Synthetic query metric {tag}",
            data_type="numeric",
            default_unit_id=unit.id,
            is_active=True,
            is_reviewed=True,
            current_version=1,
        )
        db.add(metric)
        metrics.append(metric)
    db.flush()
    return metrics


def _seed_runs(db, experiment_id, metrics, *, count, points):
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    runs = []
    for index in range(count):
        run = Run(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            experiment_id=experiment_id,
            name=f"Query run {index}",
            status="completed",
            origin_ts_utc=origin,
            origin_kind="declared",
            data_revision=0,
        )
        db.add(run)
        runs.append(run)
    db.flush()
    for run in runs:
        for metric in metrics:
            for point in range(points):
                db.add(
                    Measurement(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=1,
                        unit_id=metric.default_unit_id,
                        time_hours=float(point),
                        ts_utc=origin + timedelta(hours=point),
                        value_numeric=float(point + 1),
                        quality="good",
                    )
                )
    db.flush()
    establish_scientific_read_fixture(db, run_ids=[run.id for run in runs])
    return runs


class Fixture:
    """One seeded sandbox with runs, metrics and a client authorised as its scientist."""

    def __init__(self, client, engine, run_ids, metric_ids, experiment_id):
        self.client = client
        self.engine = engine
        self.run_ids = run_ids
        self.metric_ids = metric_ids
        self.experiment_id = experiment_id


@contextmanager
def seeded_query_fixture(guarded_database, monkeypatch, api_client):
    """Seed a sandbox study with two runs of two metrics and a client for its scientist."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    with Session(engine) as db:
        seed_development(db)
        db.commit()
    client = api_client(principal=actor)
    try:
        created = client.post(
            "/api/experiments",
            headers={"Idempotency-Key": str(uuid4())},
            json={"name": "Typed query study", "experiment_type": "optimization"},
        )
        assert created.status_code == 201, created.text
        experiment_id = UUID(created.json()["result"]["id"])
        with Session(engine) as db:
            metrics = _seed_metrics(db, 2)
            runs = _seed_runs(db, experiment_id, metrics, count=2, points=6)
            metric_ids = [metric.id for metric in metrics]
            run_ids = [run.id for run in runs]
            db.commit()
        yield Fixture(client, engine, run_ids, metric_ids, experiment_id)
    finally:
        engine.dispose()


METRIC_CODE = "frame_alpha"
ANCHOR = "inoculation"
BASE_TS = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)


@dataclass(frozen=True)
class ComparisonFrameCohort:
    """Run ids of one seeded cohort, one run per alignment case."""

    anchored: str
    no_anchor: str
    partial: str
    declared_partial: str
    projected: str


def _metric_type(db: Session) -> MeasurementType:
    existing = db.query(MeasurementType).filter(MeasurementType.code == METRIC_CODE).one_or_none()
    if existing is not None:
        return existing
    metric = MeasurementType(
        id=uuid4(),
        code=METRIC_CODE,
        name="Frame Alpha",
        current_version=1,
        measurement_category="offline_assay",
    )
    db.add(metric)
    db.flush()
    return metric


def _run(db: Session, name: str, origin: datetime | None = None) -> Run:
    run = Run(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        name=name,
        status="completed",
        origin_ts_utc=origin,
        origin_kind="declared" if origin is not None else None,
    )
    db.add(run)
    db.flush()
    return run


def _measurement(run: Run, metric_id, time_hours: float, value: float, ts_utc: datetime | None):
    return Measurement(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        run_id=run.id,
        measurement_type_id=metric_id,
        measurement_type_version=1,
        time_hours=time_hours,
        ts_utc=ts_utc,
        quality="good",
        value_numeric=value,
    )


def seed_comparison_cohort(
    database_url: str, shift: timedelta, file_hours_offset: float = 0.0
) -> ComparisonFrameCohort:
    """Seed one cohort `shift` later on the calendar, its file-relative hours rebased.

    `file_hours_offset` moves only the rows a `Time (h)` source contributed, which carry
    no instant and are in the file's own frame, not the run's calendar.
    """
    origin = BASE_TS + shift
    anchor_ts = origin + timedelta(hours=1)
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric_id = _metric_type(db).id

            anchored = _run(db, f"Anchored {shift}")
            no_anchor = _run(db, f"No anchor {shift}")
            partial = _run(db, f"Partial {shift}")
            declared_partial = _run(db, f"Declared partial {shift}", origin=origin)
            projected = _run(db, f"Projected {shift}", origin=origin)

            for run in (anchored, partial, declared_partial, projected):
                db.add(
                    RunEvent(
                        id=uuid4(),
                        run_id=run.id,
                        event_type=ANCHOR,
                        event_ts_utc=anchor_ts,
                        time_source="manual",
                    )
                )

            db.add_all(
                [
                    _measurement(anchored, metric_id, 1.0, 0.5, origin + timedelta(hours=1)),
                    _measurement(anchored, metric_id, 3.0, 1.5, origin + timedelta(hours=3)),
                    _measurement(anchored, metric_id, 8.0, 2.5, origin + timedelta(hours=8)),
                    _measurement(no_anchor, metric_id, 2.0, 0.8, origin + timedelta(hours=2)),
                    _measurement(partial, metric_id, 2.0, 0.9, origin + timedelta(hours=2)),
                    _measurement(partial, metric_id, 22.0 + file_hours_offset, 1.9, None),
                    _measurement(
                        declared_partial, metric_id, 2.0, 0.6, origin + timedelta(hours=2)
                    ),
                    _measurement(declared_partial, metric_id, 22.0 + file_hours_offset, 1.6, None),
                    _measurement(projected, metric_id, 2.0, 0.7, origin + timedelta(hours=2)),
                    _measurement(projected, metric_id, 6.0, 1.7, origin + timedelta(hours=6)),
                ]
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            return ComparisonFrameCohort(
                anchored=str(anchored.id),
                no_anchor=str(no_anchor.id),
                partial=str(partial.id),
                declared_partial=str(declared_partial.id),
                projected=str(projected.id),
            )
    finally:
        engine.dispose()


def compare_cohort(client: TestClient, run_ids: list[str], *, headers=None, **overrides):
    """Request a comparison with the fixture metric and anchor as defaults."""
    body = {
        "series_representation": "acquisition-v2",
        "run_ids": run_ids,
        "metrics": [METRIC_CODE],
        "event_anchor_kind": ANCHOR,
        **overrides,
    }
    return client.post("/api/runs/compare", json=body, headers=headers)


def seed_comparison_event_run(
    database_url: str,
    events: list[tuple[str, float | None]],
    measured_hours: list[float],
    *,
    metric_code: str = METRIC_CODE,
) -> tuple[str, list]:
    """Seed one run at BASE_TS with events at hour offsets and one value per measured hour."""
    origin = BASE_TS
    event_ids = [uuid4() for _ in events]
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric_id = (
                _metric_type(db).id
                if metric_code == METRIC_CODE
                else db.scalar(
                    select(MeasurementType.id).where(MeasurementType.code == metric_code)
                )
            )
            run = _run(db, "Event anchored", origin=origin)
            db.add_all(
                [
                    RunEvent(
                        id=event_id,
                        run_id=run.id,
                        event_type=event_type,
                        event_ts_utc=None if hours is None else origin + timedelta(hours=hours),
                        time_source="manual",
                    )
                    for event_id, (event_type, hours) in zip(event_ids, events, strict=True)
                ]
                + [
                    _measurement(run, metric_id, hours, 0.5, origin + timedelta(hours=hours))
                    for hours in measured_hours
                ]
            )
            establish_scientific_read_fixture(db, run_ids=[run.id])
            db.commit()
            return str(run.id), event_ids
    finally:
        engine.dispose()


@pytest.fixture
def compare_env(monkeypatch: pytest.MonkeyPatch):
    """Use the seeded development workspace for comparison requests."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")


def compare_treatment_cohort(client, run_ids, **changes):
    return compare_cohort(
        client,
        run_ids,
        **{
            "group_by": "treatment",
            "event_anchor_kind": None,
            **changes,
        },
    )


def comparison_body(response):
    assert response.status_code == 200, response.text
    return response.json()
