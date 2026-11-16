"""Shared metric and run populations for scientific query and MCP API tests."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import Measurement, MeasurementType, Run, Unit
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
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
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
