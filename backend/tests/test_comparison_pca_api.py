from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Run, Unit
from tests.analysis_plan_fixtures import StudyCase
from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("study", [StudyCase(values=(4, 6, 5, 9))], indirect=True)
def test_pca_joins_current_results_conditions_and_series_in_selection_order(study):
    url = "/api/runs/compare/pca"
    ids = [str(key) for key in reversed(study.run_ids)]
    catalog = study.client.post(url, json={"run_ids": ids}).json()["options"]
    result = next(key for key in catalog if key.startswith("result:"))
    dose = next(key for key in catalog if key.startswith("planned:"))
    peak = next(key for key in catalog if key.startswith("max:"))
    body = {"run_ids": ids, "variables": [result, dose, peak]}
    response = study.client.post(url, json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["fit"]["run_ids"] == ids
    assert data["fit"]["values"] == [[9, 10, 9], [5, 10, 5], [6, 2, 6], [4, 2, 4]]
    assert data["options"][dose]["levels"][ids[0]] == "10"
    assert data["options"][result]["unit"] == data["options"][peak]["unit"]
    assert study.client.post(url, json=body).json() == data

    with Session(study.engine) as db:
        db.get_one(Run, study.run_ids[0]).data_revision += 1
        db.commit()
    reviewed = study.client.post(url, json=body).json()
    assert reviewed["fit"] is None
    assert reviewed["gaps"] == [{"run_id": ids[-1], "variable": result, "reason": "stale"}]
    assert reviewed["fingerprint"] != data["fingerprint"]
    for policy, expected in [("drop_runs", ids[:-1]), ("drop_variables", ids)]:
        changed = study.client.post(url, json={**body, "missing": policy}).json()
        assert changed["fit"]["run_ids"] == expected
        assert changed["fit"]["variables"] == (
            [dose, peak] if policy == "drop_variables" else body["variables"]
        )
        assert changed["gaps"] == reviewed["gaps"]
    missing = study.client.post(url, json={"run_ids": [*ids, str(uuid4())]})
    assert missing.status_code == 404
    assert missing.json()["detail"] == {"code": "comparison_runs_not_found"}


@pytest.mark.parametrize(
    "different_version",
    [False, True],
)
def test_pca_withholds_incompatible_series_across_runs(study, different_version):
    with Session(study.engine) as db, db.begin():
        metric = db.scalars(select(MeasurementType).where(MeasurementType.code == "glucose")).one()
        run = db.get_one(Run, study.reference_id)
        point = curated_measurement(run, metric, time_hours=0, value=15, quality="good")
        if different_version:
            point.measurement_type_version += 1
        else:
            point.unit_id = db.scalars(select(Unit.id).where(Unit.symbol == "mg/L")).one()
        establish_scientific_read_fixture(db, readings=[point])
    ids = [str(key) for key in [*study.run_ids, study.reference_id]]
    response = study.client.post(
        "/api/runs/compare/pca", json={"run_ids": ids, "variables": ["mean:glucose"]}
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["fit"] is None
    assert {gap["run_id"]: gap["reason"] for gap in data["gaps"]} == {
        key: "different metric versions"
        if different_version
        else f"mixed units ({'mg/L' if key == ids[-1] else 'g/L'}), use a common unit"
        for key in ids
    }
