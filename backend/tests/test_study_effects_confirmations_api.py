"""Held-out confirmation comparisons in the Effects read."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementNormalized, MeasurementType, Run
from tests.analysis_plan_fixtures import refresh_effects_reference
from tests.analysis_plan_fixtures import study as study
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import attach_retained_source, retained_run
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import EMPTY, _revise

pytestmark = pytest.mark.integration


def _confirm(study, root, rows, *, block=None, replicate_group=None):
    start = len(study.run_ids) + 1
    ids = []
    with Session(study.engine) as db:
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        for index, (_, value) in enumerate(rows, start):
            run = retained_run(db, metric, name=f"Confirmation {index}")
            attach_retained_source(db, run, root, quota=False)
            reading = db.scalars(
                select(Measurement).where(Measurement.run_id == run.id, Measurement.time_hours == 1)
            ).one()
            reading.value_numeric = value
            db.get_one(
                MeasurementNormalized, reading.normalized_measurement_id
            ).value_numeric = value
            rewrite_run_channels(db, run.id)
            ids.append(run.id)
        db.commit()
    study.write(
        "POST",
        "/runs",
        {
            "bindings": [
                {
                    "run_id": str(run_id),
                    "unit": {
                        "position": index,
                        "sample_role": "treatment",
                        "design_role": "validation",
                        "replicate_kind": "grouped" if replicate_group else "independent",
                        "replicate_group": replicate_group,
                        "block_label": block,
                    },
                }
                for index, run_id in enumerate(ids, start)
            ]
        },
    )
    units = study.client.get(study.root + "/design-units").json()["units"]
    factors = study.client.get(study.root + "/factors").json()["factors"]
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": value,
                }
                for unit in units
                if unit["position"] >= start
                for factor, value in zip(factors, rows[unit["position"] - start][0], strict=True)
            ]
        },
    )
    study.refresh(ids)
    return ids


@pytest.mark.core
@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
def test_confirmation_mean_uses_only_current_runs_and_judges_inclusive_limits(
    study, scalar_fixture
):
    response_id = _versions(study.client, study.experiment_id)["Peak"]["id"]
    saved = _revise(
        study.client,
        study.experiment_id,
        {**EMPTY, "response_limits": [{"response_id": response_id, "lower": 6.50, "upper": 6.62}]},
    )
    assert saved.status_code == 200, saved.text
    refresh_effects_reference(study, "F")
    before = study.effects()["fit"]
    ids = _confirm(
        study,
        scalar_fixture.root,
        [
            (("3.1", "1.5", "6.05"), 6.50),
            (("3.1000000001", "1.5", "6.05"), 6.62),
            (("3.1", "1.5", "6.05"), 6.41),
        ],
    )

    fresh = study.effects()
    assert fresh["exclusions"]["validation"] == 3
    assert fresh["fit"]["residual_df"] == before["residual_df"]
    assert fresh["fit"]["residual_sd"] == before["residual_sd"]
    [group] = fresh["fit"]["confirmations"]
    assert group["block"] is None
    assert group["m"] == 3
    assert group["mean"] == pytest.approx(6.51)
    assert group["inside"] is True
    assert group["prediction"]["estimate"] == pytest.approx(6.537932, abs=1e-6)
    assert group["prediction"]["support"]["leverage"] == pytest.approx(0.745465, abs=1e-6)
    assert group["prediction"]["interval"] == pytest.approx([6.384703, 6.691161], abs=1e-6)
    runs = {run["run_id"]: run for run in group["runs"]}
    assert [runs[str(run_id)]["limits"][0]["verdict"] for run_id in ids] == ["pass", "pass", "fail"]

    with Session(study.engine) as db:
        db.get_one(Run, ids[-1]).data_revision += 1
        db.commit()

    stale = study.effects()
    assert stale["inputs_digest"] != fresh["inputs_digest"]
    [group] = stale["fit"]["confirmations"]
    assert group["m"] == 2
    assert group["mean"] == pytest.approx(6.56)
    assert group["prediction"]["interval"] == pytest.approx([6.373292, 6.702572], abs=1e-6)
    run = next(run for run in group["runs"] if run["run_id"] == str(ids[-1]))
    assert run["value"] is None
    assert run["limits"][0]["verdict"] == "unknown"


@pytest.mark.parametrize("study", ["blocked-composite"], indirect=True)
def test_grouped_confirmations_use_the_declared_fitted_block_and_one_new_unit(
    study, scalar_fixture
):
    refresh_effects_reference(study, "E2")
    _confirm(
        study,
        scalar_fixture.root,
        [(("1.95", "0.35"), 5.25), (("1.95", "0.35"), 5.35)],
        block="late",
        replicate_group="Same preparation",
    )

    [group] = study.effects()["fit"]["confirmations"]
    assert group["block"] == "late"
    assert group["m"] == 2
    assert group["units"] == 1
    assert group["grouped_units"] is True
    assert group["mean"] == pytest.approx(5.30)
    assert group["prediction"]["estimate"] == pytest.approx(5.488452, abs=1e-6)
    assert group["prediction"]["support"]["leverage"] == pytest.approx(0.2380952381)
    assert group["inside"] is False
