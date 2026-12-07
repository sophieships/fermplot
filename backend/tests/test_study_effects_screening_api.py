"""Exploratory screening and refusals for saturated designs over HTTP."""

import math

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementNormalized
from tests.analysis_plan_fixtures import study as study
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("study", "log_scale"), [("lenth", False), ("lenth-log", True)], indirect=["study"]
)
def test_saturated_fraction_reports_exploratory_effects(study, log_scale):
    with Session(study.engine) as db:
        for index, run_id in enumerate(study.run_ids):
            a = 1 if index % 2 else -1
            response = (
                4
                - 0.8 * a
                + sum(
                    0.05 * (-1 if (index & column).bit_count() % 2 else 1) for column in range(2, 8)
                )
            )
            reading = db.scalars(
                select(Measurement).where(Measurement.run_id == run_id, Measurement.time_hours == 1)
            ).one()
            value = math.exp(response) if log_scale else response
            reading.value_numeric = value
            db.get_one(
                MeasurementNormalized, reading.normalized_measurement_id
            ).value_numeric = value
            rewrite_run_channels(db, run_id)
        db.commit()
    study.refresh(study.run_ids)

    response = study.effects()

    assert response["outcome"] == "fitted"
    fit = response["fit"]
    assert (fit["kind"], fit["residual_df"], fit["effect_count"]) == ("exploratory", 0, 7)
    assert not fit.get("candidates")
    assert fit["pseudo_df"] == pytest.approx(2.3333333333)
    effect = fit["effects"][-1]
    assert effect["term"] == "A"
    assert effect["beyond_me"] and effect["beyond_sme"]
    assert all(not row["beyond_me"] for row in fit["effects"][:-1])
    assert effect["plotting_position"] == pytest.approx(1.802743, abs=1e-6)
    assert "p_value" not in str(fit)
    assert "power" not in fit
    convention = next(
        choice for choice in response["choices"] if choice["key"] == "effects_test_level_and_power"
    )
    assert convention["value"] == {"test_level": 0.05}
    method = next(
        choice for choice in response["choices"] if choice["key"] == "effects_lenth_screening"
    )
    assert method["value"] == "Lenth’s method"
    assert method["origin"] == {
        "kind": "default",
        "rule_id": "lenth_screening",
        "rule_version": 1,
        "facts": [],
    }
    if log_scale:
        assert effect["log_effect"] == pytest.approx(-1.6)
        assert effect["log_abs_effect"] == pytest.approx(1.6)
        assert effect["effect"] == pytest.approx(0.20189652)
        assert effect["abs_effect"] == pytest.approx(4.95303242)
        assert [fit[key] for key in ("pse", "me", "sme")] == pytest.approx(
            [1.161834, 1.758, 3.865], abs=0.004
        )
        assert [fit[key] for key in ("log_pse", "log_me", "log_sme")] == pytest.approx(
            [0.15, 0.564, 1.352], abs=0.001
        )
    else:
        assert effect["effect"] == pytest.approx(-1.6)
        assert effect["abs_effect"] == pytest.approx(1.6)
        assert [fit[key] for key in ("pse", "me", "sme")] == pytest.approx(
            [0.15, 0.564, 1.352], abs=0.001
        )


@pytest.mark.parametrize("study", ["lenth-lost"], indirect=True)
def test_saturated_fraction_with_one_run_lost_keeps_the_refusal(study):
    study.refresh(study.run_ids)

    response = study.effects()

    assert response["outcome"] == "refused"
    assert response["refusal"]["reason"] == "no_residual_degrees_of_freedom"
