"""A final-time tie: the runs list summary and last:v1 both withhold the last value."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.models.domain import MeasurementType, Run
from app.services import measurement_channels
from tests.retained_execution_fixtures import prepare
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture


def _add_readings(fixture, readings):
    """Seed (time, value, quality) rows one per call, so each takes the next higher origin."""
    with Session(fixture.engine) as db:
        run = db.get_one(Run, fixture.run_id)
        metric = db.get_one(MeasurementType, fixture.spec.input.metric_id)
        for time_hours, value, quality in readings:
            establish_scientific_read_fixture(
                db,
                readings=[
                    curated_measurement(
                        run, metric, time_hours=time_hours, value=value, quality=quality
                    )
                ],
            )
        db.commit()
        return metric.code


def _summary_last(fixture, code):
    with TestClient(app) as client:
        response = client.get(
            "/api/runs/summary",
            params=[("ids", str(fixture.run_id)), ("columns", f"metric:{code}:last")],
        )
    assert response.status_code == 200, response.text
    return response.json()["runs"][0]["metrics"][0]


@pytest.mark.integration
@pytest.mark.parametrize("chunk_size", [1, 100])
def test_a_final_time_tie_has_no_last_value_in_the_summary_or_last_v1(
    scalar_fixture, monkeypatch, chunk_size
):
    monkeypatch.setattr(measurement_channels, "CHUNK_POINTS", chunk_size)
    fixture = scalar_fixture
    # 1.0 takes the lower origin and 2.0 the higher.
    code = _add_readings(fixture, [(10.0, 1.0, "good"), (10.0, 2.0, "good")])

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


@pytest.mark.integration
def test_a_later_bad_reading_does_not_move_the_final_time(scalar_fixture):
    code = _add_readings(
        scalar_fixture, [(10.0, 1.0, "good"), (10.0, 2.0, "suspect"), (20.0, 9.0, "bad")]
    )

    last = _summary_last(scalar_fixture, code)
    assert last["value"] is None
    assert last["tie_count"] == 2


@pytest.mark.integration
def test_a_bad_reading_at_the_final_time_is_not_part_of_the_tie(scalar_fixture):
    code = _add_readings(scalar_fixture, [(10.0, 1.0, "good"), (10.0, 2.0, "bad")])

    last = _summary_last(scalar_fixture, code)
    assert last["value"] == 1.0
    assert last["tie_count"] == 1
