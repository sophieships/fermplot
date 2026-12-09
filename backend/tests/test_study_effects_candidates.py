"""Candidate predictions across fitted responses in the Effects read."""

from dataclasses import replace
from uuid import uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects_screening import EffectsScreeningFit
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale
from app.services.effects.retained import read as study_effects_read
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects_reference import _fixture
from tests.test_study_effects_screening import lenth_example_iv as lenth_example_iv


@pytest.fixture
def read_box(prepared_studies):
    fixture = _fixture("F")["inputs"]
    factors = [ActiveFactor(uuid4(), factor["name"], 1, "numeric") for factor in fixture["factors"]]

    def read(acetate, *, objective=ResponseObjective.MAXIMIZE):
        yield_response = prepared_studies.response("Yield").model_copy(
            update={"objective": objective}
        )
        limited = prepared_studies.response("Acetate").model_copy(
            update={"objective": ResponseObjective.DESCRIPTIVE}
        )
        study = prepared_studies.study(
            [yield_response, limited],
            [
                prepared_studies.run(
                    {yield_response.id: row["response"], limited.id: value},
                    {
                        factor.id: level
                        for factor, level in zip(factors, row["levels"], strict=True)
                    },
                    design_role=(
                        "center_point" if row["levels"] == ["1.95", "0.35", "3.75"] else "factorial"
                    ),
                )
                for row, value in zip(fixture["units"], acetate, strict=True)
            ],
        )
        limits = {limited.id: AnalysisPlanResponseLimit(response_id=limited.id, upper=2)}
        effects, _, _ = study_effects(
            study,
            factors,
            prepared_studies.raw(study),
            replace(EFFECTS_PLAN, response_limits=limits),
        )
        return effects.model_dump(mode="json")["responses"]

    return read


@pytest.mark.parametrize(
    ("estimate", "noise", "bounds", "verdict"),
    [
        (1.6, 0.29657566169427, (1.1, 2.1), "unknown"),
        (1.6, 0.17794539701656, (1.3, 1.9), "pass"),
        (2.2, 0.08897269850828, (2.05, 2.35), "fail"),
    ],
)
def test_acetate_limit_uses_its_own_fit_at_the_candidate(
    read_box, estimate, noise, bounds, verdict
):
    optimized, acetate = read_box([estimate] * 13 + [estimate + noise, estimate - noise])

    [candidate] = optimized["fit"]["candidates"]
    [limit] = candidate["limits"]
    assert limit["prediction"]["estimate"] == pytest.approx(estimate)
    assert limit["verdict"] == verdict
    assert limit["bounds"] == limit["prediction"]["one_sided"]
    assert limit["bounds"] == pytest.approx(bounds, abs=1e-6)
    assert not acetate["fit"].get("candidates")


def test_limited_responses_do_not_constrain_the_search(read_box):
    rows = _fixture("F")["inputs"]["units"]
    optimized, acetate = read_box([None if row["levels"][0] == "3.25" else 1.6 for row in rows])

    [candidate] = optimized["fit"]["candidates"]
    assert candidate["coded"]["A"] == pytest.approx(0.887968, abs=1e-6)
    [limit] = candidate["limits"]
    assert acetate["fit"]["supported_region"]["tested_ranges"]["A"] == [-1, 0]
    support = limit["prediction"]["support"]
    assert support["status"] == "outside_range" and support["factors"] == ["A"]


def test_descriptive_quadratic_has_no_candidate(read_box):
    responses = read_box([1.6] * 15, objective=ResponseObjective.DESCRIPTIVE)

    assert [response["fit"]["model"] for response in responses] == ["full_quadratic"] * 2
    assert all(not response["fit"].get("candidates") for response in responses)


def test_exploratory_response_limit_has_an_unknown_verdict(read_box, lenth_example_iv, monkeypatch):
    units, factors = lenth_example_iv
    screening = fit_study_effects(
        units, factors, Scale.RAW, test_level=0.05, power=0.8, model="two_factor_interactions"
    )
    assert isinstance(screening, EffectsScreeningFit)
    fit_response = study_effects_read.fit_effects_design

    def fit(design, values, *args, **kwargs):
        if all(row == [0.25] for row in values):
            return screening
        return fit_response(design, values, *args, **kwargs)

    monkeypatch.setattr(study_effects_read, "fit_effects_design", fit)
    optimized, acetate = read_box([0.25] * 15)

    assert acetate["fit"]["kind"] == "exploratory"
    [candidate] = optimized["fit"]["candidates"]
    [limit] = candidate["limits"]
    assert (limit["verdict"], limit["reason"]) == ("unknown", "exploratory_screening")
    assert limit["prediction"] is None
    assert limit["bounds"] is None
