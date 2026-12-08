"""Effects level identity over the experiment and matrix reads."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit
from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import attach_retained_source, retained_run
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("change_unit", [False, True], ids=["same-unit", "different-unit"])
def test_a_factor_rename_preserves_levels_with_equal_decimals(study, change_unit):
    (factor,) = study.client.get(study.root + "/factors").json()["factors"]
    units = study.client.get(study.root + "/design-units").json()["units"]
    assignments = [
        {
            "unit_id": unit["id"],
            "factor_id": factor["id"],
            "kind": "planned",
            "value_numeric": level,
        }
        for unit, level in zip(units, ("30", "30.0", "40", "40"), strict=True)
    ]
    study.write("PUT", "/conditions", {"assignments": assignments})
    study.refresh(study.run_ids)
    before = study.effects()
    assert before["outcome"] == "fitted"
    assert sorted(point["levels"] for point in before["fit"]["design_points"]) == [
        ["30"],
        ["30"],
        ["40"],
        ["40"],
    ]

    revision = {"id": factor["id"], "name": "Revised dose"}
    if change_unit:
        with Session(study.engine) as db:
            unit_id = db.scalars(select(Unit.id).where(Unit.symbol == "g/L")).one()
        revision.update(unit_id=str(unit_id), dimensionless=False)
    study.write("PUT", "/factors", {"factors": [revision]})
    renamed = study.effects()
    assert renamed["outcome"] == "fitted"
    assert renamed["fit"]["factors"] == ["Revised dose"]
    study.write("PUT", "/conditions", {"assignments": [assignments[1], assignments[3]]})
    response = study.effects()

    if change_unit:
        assert response["outcome"] == "refused"
        assert response["refusal"]["factors"] == ["Revised dose"]
        assert response["refusal"]["reason"] == "factor_units_differ"
    else:
        assert response["outcome"] == "fitted"
        assert response["fit"] == renamed["fit"]


@pytest.mark.parametrize("study", ["mixed"], indirect=True)
def test_an_added_categorical_level_fits_alongside_older_assignments(study, scalar_fixture):
    dose, feed = study.client.get(study.root + "/factors").json()["factors"]
    study.write(
        "PUT",
        "/factors",
        {"factors": [{"id": feed["id"], "levels": ["low:light", "high:light", "medium:light"]}]},
    )
    bindings = []
    with Session(study.engine) as db:
        metric = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        for position, level in enumerate(("2", "10"), 5):
            run = retained_run(db, metric, name=f"Medium light {level}")
            attach_retained_source(db, run, scalar_fixture.root, quota=False)
            bindings.append(
                {
                    "run_id": str(run.id),
                    "unit": {
                        "position": position,
                        "sample_role": "treatment",
                        "design_role": "factorial",
                        "replicate_kind": "independent",
                    },
                }
            )
        db.commit()
    study.write("POST", "/runs", {"bindings": bindings})
    units = study.client.get(study.root + "/design-units").json()["units"]
    assignments = []
    for unit, level in zip(units[4:], ("2", "10"), strict=True):
        assignments.extend(
            (
                {
                    "unit_id": unit["id"],
                    "factor_id": dose["id"],
                    "kind": "planned",
                    "value_numeric": level,
                },
                {
                    "unit_id": unit["id"],
                    "factor_id": feed["id"],
                    "kind": "planned",
                    "value_categorical": "medium:light",
                },
            )
        )
    study.write("PUT", "/conditions", {"assignments": assignments})
    study.refresh([*study.run_ids, *(binding["run_id"] for binding in bindings)])

    response = study.effects()

    assert response["outcome"] == "fitted", response["refusal"]
    fit = response["fit"]
    assert len(fit["units"]) == 6
    assert {point["levels"][1] for point in fit["design_points"]} == {
        "low:light",
        "high:light",
        "medium:light",
    }
