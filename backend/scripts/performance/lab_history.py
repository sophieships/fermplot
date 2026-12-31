"""Load 400 runs into an empty, migrated test database for local browser measurements.

Run with the browser journey's development JWT settings, frontend origin and password.
Screen 00 binds Batch 000 through 047 into eight treatments. Batch 350 onward have
one-second temperature and dissolved oxygen readings. No raw files are retained.
"""

import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.test_database import apply_test_database_environment, own_test_database
from app.models.domain import Experiment, MeasurementType, Run, Workspace
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture


def _history(db: Session) -> tuple[UUID, UUID]:
    workspace = db.scalars(select(Workspace).filter_by(slug="browser-journey")).one()
    metrics = db.scalars(select(MeasurementType).order_by(MeasurementType.code)).all()
    db.add_all(
        MeasurementType(code=f"sensor_{i}", name=f"Sensor {i}") for i in range(len(metrics), 150)
    )
    channels = [metric for metric in metrics if metric.default_unit_id]
    if len(channels) != 20:
        raise ValueError("Expected 20 metrics with canonical units")
    studies = [
        Experiment(id=uuid4(), workspace_id=workspace.id, name=f"Screen {i:02d}", status="active")
        for i in range(60)
    ]
    db.add_all(studies)
    db.flush()
    readings = []
    for index in range(400):
        study = studies[0 if index < 48 else 1 + (index - 48) % 59]
        run = Run(
            id=uuid4(),
            workspace_id=workspace.id,
            experiment_id=study.id,
            name=f"Batch {index:03d}",
            status="completed",
            data_revision=1,
            origin_ts_utc=datetime(2024, 1, 1, tzinfo=UTC) + timedelta(days=index),
            origin_kind="declared",
            run_metadata={"program": "Screen", "site": f"Lab {index % 4}"},
        )
        db.add(run)
        readings.extend(
            curated_measurement(run, metric, time_hours=0, value=5, quality="good")
            for metric in channels
        )
    db.flush()
    establish_scientific_read_fixture(
        db, readings=readings, coordinate_frame="source_relative", new_acquisition=True
    )
    db.execute(
        text("""
        INSERT INTO experiment_design_units
            (workspace_id,experiment_id,current_run_id,position,sample_role,replicate_kind)
        SELECT workspace_id,experiment_id,id,
            row_number() OVER (PARTITION BY experiment_id ORDER BY name),'treatment','independent'
        FROM runs
    """)
    )
    db.execute(
        text("""
        INSERT INTO experiment_unit_bindings (workspace_id,experiment_id,unit_id,run_id)
        SELECT workspace_id,experiment_id,id,current_run_id FROM experiment_design_units
    """)
    )
    db.execute(
        text("""
        INSERT INTO samples (run_id,sample_code,sample_time_hours)
        SELECT id, 'S' || i, i * 2 FROM runs CROSS JOIN generate_series(1,30) i
    """)
    )
    # Expand only after the fixture loader has created the acquisition and unit evidence.
    db.execute(
        text("""
        WITH signals AS MATERIALIZED (
            SELECT n, array_agg(i ORDER BY i) AS rows,
                array_agg(i::float8 / hz ORDER BY i) AS times,
                array_agg(5 + 4*sin(i/5000.0) + 0.05*sin(i*12.9898) ORDER BY i) AS vals
            FROM (VALUES (4320,60), (86400,3600)) signals(n,hz)
            CROSS JOIN LATERAL generate_series(0,n-1) i GROUP BY n
        )
        UPDATE measurement_channels c SET row_index=s.rows, time_hours=s.times, value=s.vals,
            point_count=s.n, last_time_hours=s.times[s.n], last_value=s.vals[s.n],
            min_value=(SELECT min(v) FROM unnest(s.vals) v),
            max_value=(SELECT max(v) FROM unnest(s.vals) v),
            unit_review=jsonb_set(unit_review,'{groups,0,rows,0,1}',to_jsonb(s.n-1))
        FROM runs r, measurement_types m, signals s
        WHERE c.run_id=r.id AND c.measurement_type_id=m.id AND
            s.n=CASE WHEN r.name >= 'Batch 350' AND m.code IN ('temperature','do')
                THEN 86400 ELSE 4320 END
    """)
    )

    return workspace.id, studies[0].id


def _treatments(workspace_id: UUID, study_id: UUID, password: str) -> None:
    from app.main import app
    from tests.planning_fixtures import _design_edit

    with TestClient(app, base_url=os.environ["BROWSER_FRONTEND_ORIGIN"]) as client:
        client.post(
            "/api/auth/login", json={"email": "browser-journey@example.test", "password": password}
        ).raise_for_status()
        client.headers["X-Workspace-ID"] = str(workspace_id)
        path = f"/api/experiments/{study_id}"
        feed = {"name": "Feed setting", "position": 1, "kind": "numeric", "dimensionless": True}
        _design_edit(client, study_id, "factors", {"factors": [feed]}).raise_for_status()
        factor = client.get(f"{path}/factors").json()["factors"][0]
        units = client.get(f"{path}/design-units").json()["units"]
        assignments = [
            {
                "unit_id": unit["id"],
                "factor_id": factor["id"],
                "kind": "planned",
                "value_numeric": str(1 + (unit["position"] - 1) % 8),
            }
            for unit in units
        ]
        _design_edit(
            client, study_id, "conditions", {"assignments": assignments}
        ).raise_for_status()


def main() -> None:
    config = apply_test_database_environment()
    from app.db.database import SessionLocal
    from tests.browser_journey import _bootstrap
    from tests.unit_resolution_support import adopt_default_units

    with own_test_database(config):
        with SessionLocal() as db:
            if db.scalar(select(Run.id).limit(1)):
                raise ValueError("Use an empty browser journey database")
        password = os.environ["BROWSER_JOURNEY_PASSWORD"]
        _bootstrap(password)
        adopt_default_units(
            {
                "ph": "pH",
                "do": "%",
                "agitation": "RPM",
                "glucose": "g/L",
                "vessel_volume": "L",
                "vessel_weight": "kg",
            }
        )
        with SessionLocal.begin() as db:
            workspace_id, study_id = _history(db)
        _treatments(workspace_id, study_id, password)


if __name__ == "__main__":
    main()
