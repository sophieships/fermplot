"""A final-time tie: the runs list summary and last:v1 both withhold the last value."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.models.domain import Measurement, MeasurementType, Run
from tests.retained_execution_fixtures import prepare
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_read_fixtures import establish_scientific_read_fixture


@pytest.mark.integration
def test_a_final_time_tie_has_no_last_value_in_the_summary_or_last_v1(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        run = db.get(Run, fixture.run_id)
        metric = db.get(MeasurementType, fixture.spec.input.metric_id)
        for value in (1.0, 2.0):
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=metric.current_version,
                    unit_id=metric.default_unit_id,
                    time_hours=10.0,
                    value_numeric=value,
                    quality="good",
                )
            )
            db.flush()
            # One row per call, so 1.0 takes the lower origin and 2.0 the higher.
            establish_scientific_read_fixture(db, run_ids=[run.id])
        db.commit()
        code = metric.code

    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[
                ("ids", str(fixture.run_id)),
                ("columns", f"metric:{code}:last"),
                ("columns", f"metric:{code}:max"),
            ],
        )
    assert response.status_code == 200, response.text
    last, maximum = response.json()["runs"][0]["metrics"]
    assert last["value"] is None
    assert last["tie_count"] == 2
    assert last["unavailable_reason"] is None
    assert maximum["value"] == 3.0
    assert maximum["tie_count"] is None

    spec = fixture.spec.model_copy(
        update={"calculation": fixture.spec.calculation.model_copy(update={"method": "last:v1"})}
    )
    prepared, _guard = prepare(SimpleNamespace(**{**vars(fixture), "spec": spec}))
    result = prepared.context.result
    assert result.outcome == "ambiguous"
    assert result.reason == "tied_winning_time"
    assert result.value is None
    assert result.tie_count == 2
