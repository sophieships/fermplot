"""Development references for selection, independent confirmations and scoring."""

import math
from dataclasses import replace
from decimal import Decimal
from uuid import UUID

import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects import EffectsFit
from app.services.effects.fit import EffectsPredictor, named_prediction
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from scripts.effects_reference.predictions import limit_verdict
from scripts.study_calibration.selection import (
    LOWER,
    POINTS,
    UPPER,
    Choice,
    Forecast,
    confirmation,
    finite_menu,
    quadratic,
    score,
    training,
)
from scripts.study_calibration.surfaces import tally
from tests.high_precision_ols import fit_high_precision_ols
from tests.prepared_study_fixtures import EFFECTS_PLAN, _raw, _response, _run, _study

pytestmark = pytest.mark.reference

FACTORS = tuple(ActiveFactor(UUID(int=i), name, 1, "numeric") for i, name in enumerate("ABC", 1))
PRIMARY = _response("Primary")
SECONDARY = _response("Secondary").model_copy(
    update={"objective": ResponseObjective.DESCRIPTIVE, "is_primary": False, "position": 2}
)
LIMITS = {
    PRIMARY.id: AnalysisPlanResponseLimit(response_id=PRIMARY.id, lower=LOWER),
    SECONDARY.id: AnalysisPlanResponseLimit(response_id=SECONDARY.id, upper=UPPER),
}
PLAN = replace(EFFECTS_PLAN, response_limits=LIMITS, constrain_candidates=True)


def test_fixed_and_selected_gaussian_prediction_coverage_matches_r():
    """Match R 4.4.2 coverage counts on 4,096 Box-Behnken draws (5 residual df).

    Export training + confirmation draws with numpy.savetxt (primary rows stacked above
    secondary rows, 15 training columns then 1 fresh value), then in R:
      d <- as.matrix(read.table(file))
      fit <- lm.fit(X, t(d[, 1:15]))
      selected <- max.col(t(fit$fitted.values[, 1:4096]), "first")
      # Evaluate T = (F - Y) / (s * sqrt(1 + h)) with diag(X %*% solve(crossprod(X)) %*% t(X))
      # against qt(.95, 5), qt(.975, 5), and Bonferroni qt(1 - .05/26, 5).
    """
    menu = finite_menu(4096)
    assert menu["fixed"] == {
        "primary_bias": pytest.approx(0.00062789944821),
        "lower": 3907,
        "two_sided": 3907,
        "joint": 3732,
        "joint_bonferroni": 4081,
    }
    assert menu["selected"] == {
        "primary_bias": pytest.approx(1.36579588324643),
        "lower": 3287,
        "two_sided": 3645,
        "joint": 3254,
        "joint_bonferroni": 4063,
    }


def _unit(index, point, values, role):
    return _run(
        {PRIMARY.id: values[0], SECONDARY.id: values[1]},
        {factor.id: str(x) for factor, x in zip(FACTORS, point, strict=True)},
        id=UUID(int=100 + index),
        block_label=None,
        design_role=role,
    )


def _rows(values):
    return [
        _unit(i, point, pair, "factorial" if point.any() else "center_point")
        for i, (point, pair) in enumerate(zip(POINTS, values, strict=True))
    ]


def _forecast(values, setting, named, limit, column):
    reference = fit_high_precision_ols([quadratic(*p) for p in POINTS.tolist()], values)
    row = quadratic(*map(float, setting))
    mean = reference.estimate(row)
    leverage = reference.covariance(row, row)
    assert max(map(abs, setting)) <= 1 and leverage <= 0.75 * (1 + 1e-9)
    se = reference.sd * math.sqrt(1 + leverage)
    one = 2.015048373333022 * se
    two = 2.570581835636314 * se
    single = (mean - one, mean + one)
    declared = (-1.5, None) if column == 0 else (None, 2.0)
    kind = "minimum" if column == 0 else "maximum"
    expected = limit_verdict({"one_sided": single}, kind, declared)
    for prediction in (named.prediction, limit.prediction):
        assert prediction.block is None and prediction.runs == 1
        assert prediction.support.status in ("tested", "untested")
        assert prediction.support.leverage == pytest.approx(leverage, abs=1e-12)
        assert prediction.estimate == pytest.approx(mean, abs=1e-12)
        assert prediction.one_sided == pytest.approx(single, abs=1e-11), "one-sided bounds"
        assert prediction.prediction == pytest.approx((mean - two, mean + two), abs=1e-11)
    for reported in (named.limit, limit):
        assert reported.bounds == pytest.approx(single, abs=1e-11)
        assert reported.verdict == expected["verdict"], "predicted verdict"
        assert (reported.lower, reported.upper) == declared, "declared limits"
    prediction = named.prediction
    return Forecast(prediction.estimate, prediction.one_sided, prediction.prediction)


def _select(values, plan=PLAN):
    study = _study([PRIMARY, SECONDARY], _rows(values))
    read, predictors, _ = study_effects(study, FACTORS, _raw(study), plan)
    primary, secondary = read.responses
    assert (primary.response_id, secondary.response_id) == (PRIMARY.id, SECONDARY.id)
    if primary.withheld:
        assert primary.withheld == "no_current_values"
        return study, primary.withheld
    fit = primary.fit
    assert isinstance(fit, EffectsFit) and isinstance(secondary.fit, EffectsFit)
    if not fit.candidates:
        assert fit.candidate_refusal is not None
        assert fit.candidate_refusal.reason == "no_feasible_setting"
        return study, fit.candidate_refusal.reason
    [candidate] = fit.candidates
    setting = tuple(Decimal(candidate.natural[f.name]) for f in FACTORS)
    entries = [f"{f.id}:{candidate.natural[f.name]}" for f in FACTORS]
    forecasts = []
    for column, (response, limit) in enumerate(zip(read.responses, candidate.limits, strict=True)):
        key = response.response_id
        assert key == limit.response_id
        named = named_prediction(
            response, predictors[key], plan.response_limits[key], read.factor_ids, entries, None
        )
        assert named.prediction is not None and named.prediction.natural == candidate.natural
        forecasts.append(_forecast([v[column] for v in values], setting, named, limit, column))
    assert candidate.prediction == candidate.limits[0].prediction
    choice = Choice(setting, *forecasts)
    assert choice.accepted == all(limit.verdict == "pass" for limit in candidate.limits)
    assert not plan.constrain_candidates or choice.accepted
    return study, choice


def _check_confirmation(original, choice, observed, outcomes):
    rows = original.rows
    validation = _unit(len(rows), choice.setting, observed, "validation")
    study = _study(original.responses, [*rows, validation], experiment_id=original.experiment_id)
    read, _, _ = study_effects(study, FACTORS, _raw(study), PLAN, purpose="prediction")
    inside, passed = [], []
    for response, frozen, value in zip(
        read.responses, (choice.primary, choice.secondary), observed, strict=True
    ):
        fit = response.fit
        assert isinstance(fit, EffectsFit)
        assert {run for u in fit.units for run in u.run_ids} == {row.id for row in rows}
        [group] = fit.confirmations
        assert group.units == 1 and group.mean == value
        assert group.prediction is not None
        assert group.prediction.estimate == frozen.estimate
        assert group.prediction.interval == frozen.interval
        assert group.inside == (frozen.interval[0] <= value <= frozen.interval[1])
        inside.append(group.inside)
        [run] = group.runs
        [limit] = run.limits
        assert run.run_id == validation.id and run.value == value
        met = value >= -1.5 if response.response_id == PRIMARY.id else value <= 2.0
        assert limit.verdict == ("pass" if met else "fail")
        passed.append(limit.verdict == "pass")
    assert outcomes["joint_two_sided"] == all(inside), "confirmation coverage"
    assert outcomes["all_limits_met"] == all(passed), "observed limits"
    assert outcomes["false_acceptance"] == (choice.accepted and not all(passed)), "false pass"


@pytest.fixture(scope="module")
def starts():
    return [_select(training(i)) for i in range(4)]


@pytest.fixture(scope="module")
def selected(starts):
    return starts[0][1]


def test_enforcing_both_limits_moves_the_continuous_choice(selected):
    """Verify constrained Box-Behnken optimum against an independent R KKT check.

    At start 0 with both bounds active (primary lower > -1.5, secondary upper < 2),
    solving the zero-slack and zero-gradient KKT system by Newton iteration from
    (0.7, -0.5, -0.8, 1, 1) gives positive weights 1.461541 and 1.441228 and
    coordinates (0.712682956, -0.500086953, -0.781449083), compared within 1e-6.
    """
    _, free = _select(training(0), replace(PLAN, constrain_candidates=False))
    assert not free.accepted and free.secondary.one_sided[1] > 2
    assert selected.accepted and selected.setting != free.setting
    assert tuple(map(float, selected.setting)) == pytest.approx(
        (0.712682956, -0.500086953, -0.781449083), abs=1e-6
    )
    assert selected.primary.one_sided[0] > -1.5 and selected.secondary.one_sided[1] < 2
    rejected = score(free, (0.0, 3.0))
    assert rejected["joint_two_sided"] and not rejected["all_limits_met"]
    assert not rejected["false_acceptance"]
    assert rejected["failure_given_acceptance"] is None


@pytest.mark.parametrize(
    ("cubic", "second", "covers"), [(False, 0.56039539, True), (True, 2.78848462, False)]
)
def test_invisible_interaction_changes_only_the_confirmation(starts, cubic, second, covers):
    assert not POINTS.prod(axis=1).any()
    study, selected = starts[0]
    observed = confirmation(0, selected.setting, cubic=cubic)
    assert observed == pytest.approx((0.47155947, second), abs=1e-5)
    outcomes = score(selected, observed)
    _check_confirmation(study, selected, observed, outcomes)
    assert outcomes["joint_one_sided"] is covers
    assert outcomes["joint_two_sided"] is covers
    assert outcomes["false_acceptance"] is not covers


def test_observed_limits_are_inclusive_even_when_the_bounds_miss(starts):
    study, selected = starts[0]
    observed = (-1.5, 2.0)
    outcomes = score(selected, observed)
    _check_confirmation(study, selected, observed, outcomes)
    assert not outcomes["joint_one_sided"] and outcomes["joint_two_sided"]
    assert outcomes["all_limits_met"] and not outcomes["false_acceptance"]


def test_incomplete_confirmation_cannot_silently_change_the_denominator(selected):
    with pytest.raises(ValueError, match="two finite confirmation values"):
        score(selected, (0.0, math.nan))
    with pytest.raises(ValueError, match="without a setting"):
        score("no_feasible_setting", (0.0, 0.0))


def test_withheld_fit_and_unresolved_search_leave_conditional_estimates_empty(starts):
    _, missing = _select([(None, y) for _, y in training(0)])
    _, unresolved = starts[3]
    rates = tally([{"outcomes": score(item)} for item in (missing, unresolved)])
    assert rates["withheld"]["count"] == rates["unresolved"]["count"] == 1
    assert rates["selected"]["count"] == rates["accepted"]["count"] == 0
    assert rates["false_acceptance"]["tested"] == 2
    assert rates["false_acceptance"]["rate"] == 0
    for key in ("failure_given_acceptance", "joint_one_sided", "joint_two_sided", "all_limits_met"):
        assert rates[key]["tested"] == 0
        assert rates[key]["rate"] is rates[key]["wilson_95"] is None


def test_false_acceptance_per_start_and_failure_given_acceptance(starts):
    records = []
    for i, (study, choice) in enumerate(starts):
        new = confirmation(i, choice.setting, cubic=True) if isinstance(choice, Choice) else None
        outcomes = score(choice, new)
        if new is not None:
            _check_confirmation(study, choice, new, outcomes)
        records.append({"outcomes": outcomes})
    rates = tally(records)
    assert rates["selected"]["count"] == rates["accepted"]["count"] == 3
    assert rates["joint_one_sided"]["tested"] == rates["joint_two_sided"]["tested"] == 3
    assert rates["false_acceptance"]["count"] == rates["failure_given_acceptance"]["count"] == 2
    assert rates["false_acceptance"]["rate"] == 0.5
    conditional = rates["failure_given_acceptance"]
    assert conditional["tested"] == 3 and conditional["rate"] == pytest.approx(0.666667)
    assert conditional["wilson_95"] == pytest.approx([0.207660, 0.938508], abs=1e-6)


def test_exact_reference_rejects_common_error_in_candidate_and_named_bound(monkeypatch, selected):
    assert selected.accepted
    predict = EffectsPredictor.predict

    def narrowed(self, setting, **kwargs):
        result = predict(self, setting, **kwargs)
        result["one_sided"] = result["confidence"]
        return result

    monkeypatch.setattr(EffectsPredictor, "predict", narrowed)
    with pytest.raises(AssertionError, match="one-sided bounds"):
        _select(training(0))


def test_checker_rejects_changed_limit_even_if_verdict_still_passes(starts):
    _, selected = starts[1]
    assert selected.accepted and selected.secondary.one_sided[1] < 1.2
    stricter = LIMITS | {
        SECONDARY.id: AnalysisPlanResponseLimit(response_id=SECONDARY.id, upper=1.8)
    }
    with pytest.raises(AssertionError, match="declared limits"):
        _select(training(1), replace(PLAN, response_limits=stricter))


def test_confirmation_rejects_misreported_score(starts):
    study, selected = starts[0]
    observed = confirmation(0, selected.setting, cubic=True)
    clean = score(selected, observed)
    _check_confirmation(study, selected, observed, clean)
    with pytest.raises(AssertionError, match="false pass"):
        _check_confirmation(study, selected, observed, clean | {"false_acceptance": False})
