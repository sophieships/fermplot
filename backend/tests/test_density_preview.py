from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit
from app.services.pilot_catalogue_plans import register_pilot_plan
from tests.response_fixtures import _plan
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import attach_retained_source, retained_run
from tests.scientific_read_fixtures import curated_measurement, stage_fixture_readings

pytestmark = pytest.mark.integration


def test_viability_gated_preview_uses_the_two_catalogue_identities(
    responses, tmp_path, monkeypatch
):
    client, engine, _, _ = responses
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    with Session(engine) as db:

        def metric(code, symbol):
            item = db.scalars(select(MeasurementType).filter_by(code=code)).one()
            item.default_unit_id = db.scalars(select(Unit.id).filter_by(symbol=symbol)).one()
            item.is_reviewed = True
            return item

        density = metric("viable_cell_density", "10^6 cells/mL")
        viability = metric("viability_percent", "%")
        run = retained_run(db, density, name="Synthetic density", hours_offset=0)
        for h, value in enumerate([94.0, 90.0]):
            reading = curated_measurement(
                run,
                viability,
                time_hours=h,
                value=value,
                quality="good",
                ts_utc=run.origin_ts_utc + timedelta(hours=h),
            )
            stage_fixture_readings(db, reading)
        attach_retained_source(db, run, tmp_path)
        db.commit()

        def approve(item):
            return _plan(
                db,
                {"metric_id": item.id, "unit_id": item.default_unit_id},
                source_unit_ids=[item.default_unit_id],
            )

        plan = approve(density)
        plan = plan.model_copy(update={"metrics": [*plan.metrics, *approve(viability).metrics]})
        register_pilot_plan(db, plan=plan, operator="test-operator", activate=True)
        db.commit()
        path = f"/api/runs/{run.id}/quantities"
        window = {"kind": "interval", "start_hours": 0, "end_hours": 1}
        units = client.get(path + "/inputs").json()["calculation_units"]
        spec = {
            "input": {"metric_id": str(density.id), "source_kind": "measurements"},
            "calculation": {"method": "max:v1"},
            "selection": {"window": window},
            "output": {"unit_id": units["10^6 cell day/mL"]},
            "formula": {
                "operation": "viable_area:v1",
                "input_unit_id": str(density.default_unit_id),
                "left_name": "Density",
                "gap_hours": 1,
                "threshold": 90,
                "comparison": "at_least",
                "right": {
                    "input": {"metric_id": str(viability.id), "source_kind": "measurements"},
                    "name": "Viability",
                    "unit_id": units["%"],
                    "method": "last:v1",
                    "quality": ["good"],
                    "window": window,
                },
            },
        }
    preview = client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    value = preview.json()["value"]
    assert value["unit"] == "10^6 cell day/mL"
    assert value["result"]["value"] == pytest.approx(2 / 24), str(value["result"])
