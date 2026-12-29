"""Two-stratum ANOVA and its declaration refusals over HTTP."""

import pytest

from app.services.effects.fit import STUDY_MODEL_VERSION
from tests.analysis_plan_fixtures import StudyCase
from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration

SPLIT_PLOT = StudyCase("factorial", values=(10, 12, 15, 16, 11, 14, 13, 15))


@pytest.fixture
def split_plot(study):
    """Return the declaration, units and factors of a study prepared as ``SPLIT_PLOT``."""
    units = study.client.get(study.root + "/design-units").json()["units"]
    factors = study.client.get(study.root + "/factors").json()["factors"]

    def declare(*, labels=("P1", "P1", "P3", "P3", "P2", "P2", "P4", "P4"), **plan):
        if labels is not None:
            study.write(
                "PUT",
                "/design-units",
                {
                    "units": [
                        {"id": unit["id"], "whole_plot_label": label}
                        for unit, label in zip(units, labels, strict=True)
                    ]
                },
            )
        study.write(
            "PUT",
            "/analysis-plan",
            {
                "document": {
                    "schema_version": 1,
                    "factor_strata": [
                        {"factor_id": factor["id"], "stratum": stratum}
                        for factor, stratum in zip(factors, ("whole_plot", "sub_plot"), strict=True)
                    ],
                    **plan,
                }
            },
        )

    return declare, units, factors


@pytest.mark.reference
@pytest.mark.parametrize("study", [SPLIT_PLOT], indirect=True)
def test_split_plot_reference(study, split_plot):
    declare, _, _ = split_plot
    independent = study.effects()["fit"]["terms"]
    assert [term["p_value"] for term in independent[:2]] == pytest.approx(
        [0.01919, 0.06468], abs=0.00005
    )
    assert [term["f_statistic"] for term in independent[:2]] == pytest.approx([14.4, 6.4])

    declare()
    fit = study.effects()["fit"]

    assert fit["model_version"] == STUDY_MODEL_VERSION
    assert fit["whole_plot_error"] == pytest.approx({"sum_of_squares": 4.5, "df": 2})
    assert (fit["residual_sum_of_squares"], fit["residual_df"]) == pytest.approx((0.5, 2))
    terms = fit["terms"]
    assert [term["error_stratum"] for term in terms] == ["whole_plot", "sub_plot", "sub_plot"]
    assert [term["factors"] for term in terms] == [["Dose"], ["Feed"], ["Dose", "Feed"]]
    assert [term["sum_of_squares"] for term in terms] == pytest.approx([18, 8, 0.5])
    assert [term["numerator_df"] for term in terms] == [1, 1, 1]
    assert [term["denominator_df"] for term in terms] == [2, 2, 2]
    assert [term["f_statistic"] for term in terms] == pytest.approx([8, 32, 2])
    assert [term["p_value"] for term in terms] == pytest.approx(
        [0.1056, 0.0299, 0.2929], abs=0.00005
    )
    assert [term["resolved"] for term in terms] == [False, True, False]
    effects = {effect["factor"]: effect for effect in fit["effects"]}
    for factor, estimate, se, low, high in (
        ("Dose", 3, 1.0606601718, -1.563651, 7.563651),
        ("Feed", 2, 0.3535533906, 0.478783, 3.521217),
    ):
        effect = effects[factor]
        assert (effect["estimate"], effect["standard_error"], effect["low"], effect["high"]) == (
            pytest.approx((estimate, se, low, high), abs=0.000005)
        )

    study.write("POST", f"/runs/{study.run_ids[-1]}/unassign", {"reason": "Lost execution"})
    missing = study.effects()
    assert (missing["outcome"], missing["refusal"]["reason"]) == (
        "refused",
        "split_plot_missing_unit",
    )


@pytest.mark.parametrize("study", [SPLIT_PLOT], indirect=True)
@pytest.mark.parametrize(
    ("labels", "reason"),
    [
        (("P1", "P1", "P3", "P3", "P2", "P4", "P4", "P2"), "split_plot_whole_factor_varies"),
        (("P1", "P1", "P3", "P3", "P1", "P2", "P4", "P4"), "split_plot_unequal_size"),
        (("P1", "P1", "P3", "P3", "P2", None, "P4", "P4"), "split_plot_missing_unit"),
        pytest.param(None, "split_plot_missing_unit", id="strata-without-labels"),
    ],
)
def test_split_plot_declaration_refusals(study, split_plot, labels, reason):
    declare, _, _ = split_plot
    declare(labels=labels)
    response = study.effects()
    assert (response["outcome"], response["refusal"]["reason"]) == ("refused", reason)
    assert response["fit"] is None


@pytest.mark.parametrize("study", [SPLIT_PLOT], indirect=True)
def test_split_plot_main_effects_pool_the_omitted_interaction(study, split_plot):
    declare, _, factors = split_plot
    declare(
        effects_model="main_effects",
        factor_codings=[{"factor_id": factor["id"], "coding": "number"} for factor in factors],
    )
    fit = study.effects()["fit"]
    assert [term["error_stratum"] for term in fit["terms"]] == ["whole_plot", "sub_plot"]
    assert (fit["residual_sum_of_squares"], fit["residual_df"]) == pytest.approx((1, 3))
    assert [effect["estimate"] for effect in fit["effects"]] == pytest.approx([3, 2])


@pytest.mark.parametrize("study", [SPLIT_PLOT], indirect=True)
def test_split_plot_missing_subplot_setting_and_blocked_model(study, split_plot):
    declare, units, factors = split_plot
    declare()
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": units[1]["id"],
                    "factor_id": factors[1]["id"],
                    "kind": "planned",
                    "value_numeric": "2",
                }
            ]
        },
    )
    assert study.effects()["refusal"]["reason"] == "split_plot_missing_unit"

    study.write("PUT", "/design-units", {"units": [{"id": units[0]["id"], "block_label": "B1"}]})
    assert study.effects()["refusal"]["reason"] == "split_plot_with_blocks"

    study.write(
        "PUT", "/design-units", {"units": [{"id": units[0]["id"], "whole_plot_label": None}]}
    )
    assert study.effects()["refusal"]["reason"] == "split_plot_missing_unit"
