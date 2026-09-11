"""Shared metric and run populations for scientific query and MCP API tests."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Measurement, MeasurementType, Run, Unit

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
