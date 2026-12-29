"""Retained Effects checks in physical units through the workspace API."""

from uuid import uuid4

import pytest

from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from tests.analysis_plan_fixtures import (
    add_other_response,
    refresh_effects_reference,
    refresh_effects_values,
)
from tests.analysis_plan_fixtures import study as study
from tests.delegated_fixtures import VIEWER_USER_ID
from tests.planning_fixtures import _counts
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_study_effects_confirmations_api import _confirm
from tests.test_study_effects_prediction_api import _effects, _prediction
from tests.test_study_effects_split_plot_api import split_plot as split_plot

pytestmark = pytest.mark.integration


def _body(effects, **values):
    response = effects["responses"][0]["response_id"]
    return {
        "response_id": response,
        "inputs_digest": effects["equipment"][response]["inputs_digest"],
        **values,
    }


def _setting(effects, **values):
    return {
        effects["factor_ids"][name]: {"value": value, "half_width": width}
        for name, (value, width) in values.items()
    }


def _post(study, body, expected=200, client=None):
    answer = (client or study.client).post(study.root + "/effects/equipment", json=body)
    assert answer.status_code == expected, answer.text
    assert answer.headers["Cache-Control"] == "private, no-store"
    return answer.json()


@pytest.mark.reference
@pytest.mark.parametrize("study", [("box-behnken", "minimize")], indirect=True)
def test_box_behnken_decimal_grid_and_physical_witness(study):
    refresh_effects_reference(study, "F")
    effects = _effects(study)
    axes = {
        effects["factor_ids"][name]: {"low": low, "high": high, "step": step, "half_width": "0.1"}
        for name, low, high, step in (
            ("B", "-1.45", "2.15", "1.8"),
            ("C", "1.35", "6.15", "2.4"),
            ("A", "0.65", "3.25", "1.3"),
        )
    }
    result = _post(study, _body(effects, axes=axes))["result"]
    assert result["total_points"] == "27"
    assert result["feasible_points"] == 19
    assert result["pointwise_status"] == result["robust_status"] == "optimal"
    best = result["pointwise"]
    assert best["center"]["natural"] == {"A": "0.65", "B": "-1.45", "C": "3.75"}
    assert best["center"]["estimate"] == pytest.approx(2.940875)
    witness = best["tolerance"]["counterexample"]
    assert witness["reason"] == "outside_range"
    assert witness["natural"] == {"A": "0.55", "B": "-1.45", "C": "3.75"}
    assert result["robust"]["natural"] == {"A": "1.95", "B": "0.35", "C": "3.75"}
    setting = _setting(effects, A=("0.65", "0.1"), B=("-1.45", "0.1"), C=("3.75", "0.1"))
    assert _post(study, _body(effects, setting=setting))["result"] == best


@pytest.mark.parametrize("study", [("quadratic", "maximize")], indirect=True)
def test_filtered_read_enforces_own_and_other_limits_even_without_constrained_search(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = add_other_response(study, study.experiment_id, primary=False)
    limits = [{"response_id": peak, "lower": 4.1}, {"response_id": other, "upper": 5.8}]
    plan = {"schema_version": 1, "effects_model": "full_quadratic", "response_limits": limits}
    study.write("PUT", "/analysis-plan", {"document": plan})
    refresh_effects_values(study, [3.999, 6, 5, 4.001])

    def read():
        return study.client.get(study.root + "/effects", params={"response_ids": peak}).json()

    incomplete = read()
    assert peak not in incomplete.get("equipment", {})
    setting = _setting(incomplete, Dose=("5", "0.1"))
    body = {"response_id": peak, "inputs_digest": "0" * 64, "setting": setting}
    missing = _post(study, body, 422)
    assert missing["detail"]["code"] == "effects_equipment_unavailable"
    assert "Other response" in missing["detail"]["message"]
    assert "Reload Effects" in missing["detail"]["message"]

    study.refresh(study.run_ids, "Other response")
    effects = read()
    assert [r["response_id"] for r in effects["responses"]] == [peak]
    assert effects["equipment"] == _effects(study)["equipment"]
    request = _body(effects, setting=setting)
    passing = _post(study, request)
    assert passing["limited_responses"] == {peak: "Peak", other: "Other response"}
    assert passing["limit_runs_per_unit"] == {peak: [1, 1], other: [1, 1]}
    assert passing["result"]["center"]["estimate"] == pytest.approx(4.75)
    assert passing["result"]["tolerance"]["status"] == "pass"
    for dose, identity in (("2", peak), ("10", other)):
        failed = _post(study, _body(effects, setting=_setting(effects, Dose=(dose, "0"))))
        center = failed["result"]["center"]
        assert (center["status"], center["reason"], center["response_id"]) == (
            "violation",
            "limit_not_passed",
            identity,
        )
    axis = {"low": "9.5", "high": "10", "step": "0.25"}
    grid = _post(study, _body(effects, axes={effects["factor_ids"]["Dose"]: axis}))["result"]
    assert grid["pointwise_status"] == "infeasible"
    assert grid["rejected_example"]["response_id"] == other
    study.write("PUT", "/responses", {"responses": [{"id": other, "objective": "minimize"}]})
    assert _post(study, request, 409)["detail"]["code"] == "effects_equipment_stale"
    request = _body(read(), setting=setting)
    limits[1]["upper"] = 4.5
    study.write("PUT", "/analysis-plan", {"document": plan})
    assert _post(study, request, 409)["detail"]["code"] == "effects_equipment_stale"
    current = read()
    assert _post(study, _body(current, setting=setting))["result"]["center"]["response_id"] == other


@pytest.mark.parametrize("study", [("replicated-quadratic", "maximize")], indirect=True)
def test_equipment_identifies_mixed_unit_sizes_for_a_filtered_limit(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = add_other_response(study, study.experiment_id, primary=False)
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {"id": unit["id"], "replicate_kind": "grouped", "replicate_group": "Center"}
                for unit in units
                if unit["position"] in (3, 4)
            ]
        },
    )
    plan = {
        "schema_version": 1,
        "effects_model": "full_quadratic",
        "response_limits": [{"response_id": other, "upper": 20}],
    }
    study.write("PUT", "/analysis-plan", {"document": plan})
    refresh_effects_values(study, [2, 4, 4, 6, 2, 4])
    study.refresh(study.run_ids, "Other response")
    effects = study.client.get(study.root + "/effects", params={"response_ids": peak}).json()
    assert [row["response_id"] for row in effects["responses"]] == [peak]
    result = _post(study, _body(effects, setting=_setting(effects, Dose=("0", "0"))))
    assert result["limit_runs_per_unit"] == {other: [1, 2]}


@pytest.mark.parametrize("study", [("quadratic", "maximize")], indirect=True)
def test_partial_grid_can_neither_exclude_the_rest_nor_confirm_a_winner(study):
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "full_quadratic"}},
    )
    refresh_effects_values(study, [4, 6, 5, 4])
    effects = _effects(study)
    for step, message in (("0.3", "divides"), ("1e-19", "18 fractional places")):
        invalid = {effects["factor_ids"]["Dose"]: {"low": "2", "high": "10", "step": step}}
        detail = _post(study, _body(effects, axes=invalid), 422)["detail"]
        assert detail["code"] == "invalid_equipment_input"
        assert "Dose" in detail["message"] and message in detail["message"]
    for low, total, found in [
        ("0", "10000000000000000001", False),
        ("5", "5000000000000000001", True),
    ]:
        axes = {
            effects["factor_ids"]["Dose"]: {
                "low": low,
                "high": "10",
                "step": "0.000000000000000001",
            }
        }
        result = _post(study, _body(effects, axes=axes))["result"]
        assert result["total_points"] == total
        assert result["evaluated_points"] == 4096
        assert result["pointwise_status"] == result["robust_status"] == "budget_exhausted"
        assert (result["pointwise"] is not None) == found
        assert (result["robust"] is not None) == found
        assert result["robust_bound"] is None


@pytest.mark.reference
@pytest.mark.parametrize("study", [("blocked-composite", "maximize")], indirect=True)
def test_execution_block_is_required_and_selects_its_own_bounds(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    document = {"schema_version": 1, "response_limits": [{"response_id": peak, "upper": 5.3}]}
    study.write("PUT", "/analysis-plan", {"document": document})
    refresh_effects_reference(study, "E2")
    effects = _effects(study)
    assert effects["equipment"][peak]["block_required"]
    body = _body(effects, setting=_setting(effects, A=("1.95", "0"), B=("0.35", "0")))
    for block in (None, "absent"):
        refused = _post(study, {**body, "execution_block": block}, 422)
        assert refused["detail"]["code"] == "invalid_equipment_input"
    early = _post(study, {**body, "execution_block": "early"})
    assert early["result"]["center"]["status"] == "pass"
    late = _post(study, {**body, "execution_block": "late"})
    assert late["execution_block"] == "late"
    assert late["result"]["center"]["estimate"] == pytest.approx(5.488452, abs=1e-6)
    assert late["result"]["center"]["reason"] == "limit_not_passed"


@pytest.mark.core
@pytest.mark.parametrize("study", [("raw", "maximize")], indirect=True)
def test_viewer_can_only_check_a_current_visible_response_without_a_write(
    study, api_client, principal_factory
):
    study.refresh(study.run_ids)
    effects = _effects(study)
    viewer = api_client(
        principal=principal_factory(
            "viewer",
            id=VIEWER_USER_ID,
            principal_type="user",
            roles=[],
            workspace_id=DEVELOPMENT_SANDBOX_ID,
        )
    )
    before = _counts(study.engine)
    body = _body(effects, setting=_setting(effects, Dose=("10.000000000000000001", "0")))
    answer = _post(study, body, client=viewer)
    assert answer["result"]["center"]["reason"] == "outside_range"
    assert _post(study, {**body, "response_id": str(uuid4())}, 404, viewer) == {
        "detail": {"code": "not_found"}
    }
    assert (
        _post(study, {**body, "inputs_digest": "f" * 64}, 409)["detail"]["code"]
        == "effects_equipment_stale"
    )
    dose = effects["factor_ids"]["Dose"]
    grid = _body(effects, axes={dose: {"low": "2", "high": "10", "step": "1"}})
    assert _post(study, grid, 422)["detail"]["code"] == "effects_equipment_unavailable"
    for invalid in (
        {**body, "workspace_id": str(COMPANY_HISTORY_ID)},
        {**body, "coefficients": [1]},
        {**body, "setting": _setting(effects, Dose=("5", "-1"))},
        {**body, "setting": _setting(effects, Dose=("NaN", "0"))},
        {**body, "setting": {str(uuid4()): {"value": "5", "half_width": "1"}}},
        {**body, **grid},
    ):
        assert _post(study, invalid, 422)["detail"]["code"] == "invalid_equipment_input"
    assert (
        _post(study, {**body, "extra": "x" * 17000}, 413)["detail"]["code"]
        == "equipment_request_too_large"
    )
    outsider = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    assert _post(study, body, 404, outsider) == {"detail": {"code": "not_found"}}
    assert _counts(study.engine) == before


@pytest.mark.parametrize(
    "study", ["raw", ("mixed", "maximize"), ("lenth", "maximize")], indirect=True
)
def test_unsupported_objective_categorical_or_exploratory_fit_is_unavailable(study):
    study.refresh(study.run_ids)
    _assert_unavailable(study)


@pytest.mark.parametrize("study", [("factorial", "maximize")], indirect=True)
def test_split_plot_is_unavailable(study, split_plot):
    declare, _, _ = split_plot
    declare()
    _assert_unavailable(study)


def _assert_unavailable(study):
    effects = _effects(study)
    assert not effects.get("equipment")
    body = {
        "response_id": effects["responses"][0]["response_id"],
        "inputs_digest": "0" * 64,
        "setting": {
            key: {"value": "2", "half_width": "0"} for key in effects["factor_ids"].values()
        },
    }
    assert _post(study, body, 422)["detail"]["code"] == "effects_equipment_unavailable"


@pytest.mark.reference
@pytest.mark.parametrize("study", [("box-behnken", "minimize")], indirect=True)
def test_subset_predicts_at_complete_confirmation_and_equipment_settings(study, scalar_fixture):
    refresh_effects_reference(study, "F")
    _confirm(
        study,
        scalar_fixture.root,
        [
            (("1.95", "0.35", "3.75"), 5),
            (("1.95", "1.25", "3.75"), 6),
        ],
    )
    before = _effects(study)
    ids = before["factor_ids"]
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "effects_model": "full_quadratic",
                "model_factor_ids": [ids["C"], ids["A"]],
            },
            "reason": "Check curvature in A and C",
        },
    )
    effects = _effects(study)
    [response] = effects["responses"]
    fit = response["fit"]
    assert fit["candidate_refusal"]["reason"] == "exploratory_model"
    assert not fit.get("candidates")
    assert fit["residual_df"] == 9
    assert {group["natural"]["B"] for group in fit["confirmations"]} == {"0.35", "1.25"}
    point = {"A": "1.95", "B": "0.35", "C": "3.75"}
    predicted = _prediction(study, effects, point)["prediction"]
    assert predicted["support"]["status"] == "tested"
    assert (
        _prediction(study, effects, {**point, "B": "3"})["prediction"]["support"]["status"]
        == "outside_range"
    )
    for group in fit["confirmations"]:
        assert group["prediction"]["estimate"] == pytest.approx(predicted["estimate"])
        assert group["prediction"]["interval"] == pytest.approx(predicted["prediction"])
    setting = _setting(effects, A=("1.95", "0"), B=("0.35", "0"), C=("3.75", "0"))
    assert (
        _post(study, _body(before, setting=setting), 409)["detail"]["code"]
        == "effects_equipment_stale"
    )
    check = _post(study, _body(effects, setting=setting))["result"]
    assert check["center"]["estimate"] == pytest.approx(predicted["estimate"])
    axes = {ids[name]: {"low": value, "high": value, "step": "1"} for name, value in point.items()}
    grid = _post(study, _body(effects, axes=axes))["result"]
    assert grid["pointwise"]["center"]["estimate"] == pytest.approx(predicted["estimate"])


@pytest.mark.parametrize("study", [("box-behnken", "maximize")], indirect=True)
def test_subset_prediction_and_equipment_have_distinct_dependencies(study):
    other = add_other_response(study, study.experiment_id, primary=False)
    ids = _effects(study)["factor_ids"]
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "effects_model": "full_quadratic",
                "model_factor_ids": [ids["C"], ids["A"]],
                "constrain_candidates": True,
                "response_limits": [{"response_id": other, "upper": 8}],
            },
            "reason": "Check curvature in A and C",
        },
    )
    refresh_effects_reference(study, "F")
    before = _effects(study)
    point = {"A": "1.95", "B": "0.35", "C": "3.75"}
    prediction = _prediction(study, before, point)
    primary = before["responses"][0]["response_id"]
    assert primary not in before.get("equipment", {})

    study.refresh(study.run_ids, "Other response")
    after = _effects(study)
    assert primary in after["equipment"]
    assert before["responses"][1]["inputs_digest"] != after["responses"][1]["inputs_digest"]
    assert _prediction(study, after, point)["inputs_digest"] == prediction["inputs_digest"]
    refusal = after["responses"][0]["fit"]["candidate_refusal"]
    assert refusal["reason"] == "exploratory_model"
    assert refusal["limited_response_ids"] == [other]
