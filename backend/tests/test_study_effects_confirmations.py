"""Live confirmation groups judge resolved results from consistently declared preparations."""

import math
from dataclasses import replace
from decimal import Decimal
from itertools import permutations
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.prepared_study import PreparedEvidence
from app.schemas.retained_inputs import ScalarCensoringBounds
from app.schemas.study_effects import EffectsFit
from app.schemas.study_effects_prediction import EffectsPredictionRead
from app.services.confirmation_history import meets_original_limit
from app.services.effects.fit.result import Scale
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies

pytestmark = pytest.mark.reference

DOSE = ActiveFactor(uuid4(), "Dose", 1, kind="numeric")
ABOVE_12 = {"method": "max:v1", "right": (12.0,)}


@pytest.fixture
def live(prepared_studies):
    """Read validation runs beside a fit that predicts 5 at dose 1, with limits of 0 to 5."""
    titer = prepared_studies.response("Titer")
    fitted = [
        prepared_studies.run({titer.id: value}, {DOSE.id: dose})
        for dose, value in (("1", 4.0), ("1", 6.0), ("2", 7.0), ("2", 9.0))
    ]
    limit = AnalysisPlanResponseLimit(response_id=titer.id, lower=0, upper=5)
    plan = replace(EFFECTS_PLAN, response_limits={titer.id: limit})

    def run(value, *, method="last:v1", left=(), right=(), dose="1", **declarations):
        declarations = {"design_role": "validation", **declarations}
        made = prepared_studies.run({titer.id: value}, {DOSE.id: dose}, **declarations)
        (cell,) = made.cells
        evidence = PreparedEvidence.model_construct(
            output_unit=None,
            resolver_exclusions={"result_censored": len(left) + len(right)},
            censoring_bounds=ScalarCensoringBounds(
                left_count=len(left),
                largest_left_limit=max(left, default=None),
                right_count=len(right),
                smallest_right_limit=min(right, default=None),
            ),
        )
        scalar = cell.scalar.model_copy(update={"method": method})
        changed = cell.model_copy(update={"scalar": scalar, "evidence": evidence})
        return made.model_copy(update={"cells": [changed]})

    def respond(*runs, first=fitted[0], scale=Scale.RAW):
        study = prepared_studies.study([titer], [first, *fitted[1:], *runs])
        result, _, _ = study_effects(
            study, (DOSE,), {titer.id: prepared_studies.scale(scale)}, plan
        )
        (response,) = result.responses
        return response

    def read(*runs, **options):
        response = respond(*runs, **options)
        assert response.outcome == "fitted", response.refusal or response.withheld
        return response

    return SimpleNamespace(run=run, respond=respond, read=read)


def _observed(group):
    return {run.run_id: (run.value, run.limits[0].verdict) for run in group.runs}


def test_a_fitted_run_with_only_a_censored_assay_withholds_the_whole_fit(live):
    below_1 = live.run(None, method="max:v1", left=(1.0,), design_role="factorial")

    response = live.respond(first=below_1)

    assert (response.outcome, response.withheld) == ("withheld", "censored_response")
    assert response.exclusions == {"censored_response": 1}
    assert response.fit is None


def test_a_preparation_shared_with_a_fitted_run_is_not_an_independent_check(live):
    shared = {"replicate_kind": "grouped", "replicate_group": "P"}
    fitted = live.run(4.0, design_role="factorial", **shared)

    (group,) = live.read(
        live.run(4.0, **shared), live.run(3.0, **shared), first=fitted
    ).fit.confirmations

    assert group.reason == "replicate_group_inconsistent"
    assert group.prediction.interval is None
    assert group.units is group.mean is group.inside is None


@pytest.mark.parametrize(
    ("method", "value", "left", "right", "verdict"),
    [
        pytest.param("max:v1", 5.0, (4.0, 5.0), (), "pass", id="peak at or above every <L"),
        pytest.param("max:v1", 0.0, (0.0,), (), "pass", id="zero peak at <0"),
        pytest.param("min:v1", 6.0, (), (6.0, 9.0), "fail", id="minimum at or below every >R"),
        pytest.param("last:v1", 0.0, (), (), "pass", id="uncensored zero"),
    ],
)
def test_a_result_that_censoring_cannot_change_is_judged(live, method, value, left, right, verdict):
    run = live.run(value, method=method, left=left, right=right)

    (group,) = live.read(run).fit.confirmations

    assert _observed(group) == {run.id: (value, verdict)}
    assert (group.m, group.units, group.mean, group.inside) == (1, 1, value, True)
    assert group.reason is None


@pytest.mark.parametrize(
    ("method", "value", "left", "right"),
    [
        pytest.param("max:v1", 5.0, (), (12.0,), id="peak above 12"),
        pytest.param("max:v1", 5.0, (4.0, 9.0), (), id="peak between 5 and 9"),
        pytest.param("max:v1", None, (), (12.0,), id="peak with no number"),
        pytest.param("min:v1", 5.0, (0.5,), (), id="minimum below 0.5"),
        pytest.param("min:v1", 5.0, (), (4.0, 9.0), id="minimum between 4 and 5"),
        pytest.param("last:v1", 5.0, (0.5,), (), id="final value beside <0.5"),
    ],
)
def test_a_result_that_censoring_could_change_is_not_judged(live, method, value, left, right):
    run = live.run(value, method=method, left=left, right=right)

    (group,) = live.read(run).fit.confirmations

    assert _observed(group) == {run.id: (None, "unknown")}
    assert (group.m, group.units, group.mean, group.inside) == (0, 0, None, None)
    assert group.prediction.estimate == pytest.approx(5)
    assert (group.prediction.interval, group.reason) == (None, "censored_result")


@pytest.mark.parametrize(
    ("declarations", "units", "reason"),
    [
        pytest.param({}, 1, "censored_result", id="independent"),
        pytest.param(
            {"replicate_kind": "grouped", "replicate_group": "P"},
            0,
            "censored_result",
            id="one preparation",
        ),
        pytest.param(
            {"replicate_kind": "unspecified"}, None, "undeclared_replicates", id="undeclared"
        ),
        pytest.param({"block_label": "new"}, 1, "censored_result", id="unfitted block"),
    ],
)
def test_one_censored_run_withholds_its_groups_mean_and_keeps_the_other_verdict(
    live, declarations, units, reason
):
    censored = live.run(None, **ABOVE_12, **declarations)
    exact = live.run(4.0, method="max:v1", **declarations)

    (group,) = live.read(censored, exact).fit.confirmations

    assert _observed(group) == {censored.id: (None, "unknown"), exact.id: (4.0, "pass")}
    assert (group.m, group.units, group.mean, group.inside) == (1, units, None, None)
    assert group.observed_runs_per_unit is None
    assert group.reason == reason
    if "block_label" in declarations:
        assert group.prediction is None
    else:
        assert group.prediction.interval is None


def test_one_log_observation_retains_the_recorded_value(live):
    (group,) = live.read(live.run(3.0), scale=Scale.LOG).fit.confirmations
    assert group.mean == 3.0
    assert group.observed_runs_per_unit == (1, 1)


def test_identical_log_observations_stay_outside_the_inclusive_interval(live):
    (probe,) = live.read(
        live.run(1.0, replicate_kind="grouped", replicate_group="P"),
        scale=Scale.LOG,
    ).fit.confirmations
    assert probe.prediction is not None and probe.prediction.interval is not None
    outside = math.nextafter(probe.prediction.interval[1], math.inf)

    def repeated():
        return live.run(outside, replicate_kind="grouped", replicate_group="P")

    (group,) = live.read(repeated(), repeated(), scale=Scale.LOG).fit.confirmations

    assert group.mean == outside
    assert group.mean > group.prediction.interval[1]
    assert group.inside is False


@pytest.mark.parametrize("high", ["2.0000000001", "2.000000000000000001"])
def test_every_planned_level_in_a_close_group_must_be_in_range(live, high):
    for levels in permutations(("2", high)):
        runs = [
            live.run(14.0848698449, dose=dose).model_copy(update={"id": UUID(int=i)})
            for i, dose in enumerate(levels, 1)
        ]
        (group,) = live.read(*runs).fit.confirmations
        assert group.natural == {"Dose": Decimal("2")}
        assert group.prediction.support.status == "outside_range"
        assert group.prediction.support.factors == ("Dose",)
        assert group.inside is False


def test_a_chain_of_close_settings_has_the_same_groups_for_every_run_order(live):
    for levels in permutations(("1", "1.00000000045", "1.0000000009")):
        runs = [
            live.run(4.0, dose=dose).model_copy(update={"id": UUID(int=i)})
            for i, dose in enumerate(levels, 1)
        ]
        groups = live.read(*runs).fit.confirmations
        assert [(group.natural["Dose"], group.units) for group in groups] == [
            (Decimal("1"), 2),
            (Decimal("1.0000000009"), 1),
        ]


@pytest.mark.parametrize(("value", "verdict"), [(0.0, "pass"), (-1.0, "fail")])
def test_a_nonpositive_run_keeps_its_limit_and_the_log_forecast(live, value, verdict):
    current, other = live.run(value), live.run(4.0)
    (group,) = live.read(current, other, scale=Scale.LOG).fit.confirmations

    assert (group.m, group.units, group.reason) == (2, 2, "non_positive_response")
    assert (group.mean, group.inside, group.observed_runs_per_unit) == (None, None, None)
    assert group.prediction.interval[0] < group.prediction.estimate < group.prediction.interval[1]
    assert _observed(group) == {current.id: (value, verdict), other.id: (4.0, "pass")}


def test_rounding_onto_the_largest_fitted_level_does_not_extend_the_range(live):
    (group,) = live.read(live.run(8.0, dose="2.000000000000000001")).fit.confirmations
    assert group.prediction.support.status == "outside_range"
    assert group.prediction.support.factors == ("Dose",)


def test_outside_confirmation_does_not_describe_a_point_inside_the_range(prepared_studies):
    response = prepared_studies.response("Y")
    other = ActiveFactor(uuid4(), "B", 2, kind="numeric")
    rows = [
        prepared_studies.run({response.id: y}, {DOSE.id: a, other.id: b})
        for a, b, y in [("-1", "-1", 1.0), ("-1", "1", 2.0), ("1", "-1", 4.0), ("1", "1", 6.0)]
    ]
    validation = prepared_studies.run(
        {response.id: 5.0},
        {DOSE.id: "1.000000000000000001", other.id: "0"},
        design_role="validation",
    )
    result, _, _ = study_effects(
        prepared_studies.study([response], [*rows, validation]),
        (DOSE, other),
        {response.id: prepared_studies.scale(Scale.RAW)},
        EFFECTS_PLAN,
    )
    fit = result.responses[0].fit
    assert isinstance(fit, EffectsFit)
    (group,) = fit.confirmations
    assert group.prediction is not None
    support = group.prediction.support
    assert support.status == "outside_range"
    assert support.factors == ("Dose",)
    assert support.message is None


def test_prediction_failure_keeps_the_censoring_reason(live):
    run = live.run(None, **ABOVE_12)
    (condition,) = run.unit.conditions
    other = condition.model_copy(update={"dimensionless": False, "unit_id": uuid4()})
    unit = run.unit.model_copy(update={"conditions": [other]})
    (group,) = live.read(run.model_copy(update={"unit": unit})).fit.confirmations
    assert group.prediction is None
    assert group.reason == "censored_result"


@pytest.mark.parametrize("block", ["future", None])
def test_a_confirmation_outside_the_fitted_blocks_keeps_only_its_observed_verdict(live, block):
    run = live.run(5.0, block_label=block)
    (group,) = live.read(run).fit.confirmations
    assert _observed(group) == {run.id: (5.0, "pass")}
    assert (group.block, group.m, group.units, group.mean) == (block, 1, 1, 5.0)
    assert group.prediction is group.inside is None
    assert group.reason == "execution_block_not_fitted"


def test_a_confirmation_in_another_factor_unit_has_no_prediction(live):
    run = live.run(4.0)
    (condition,) = run.unit.conditions
    other = condition.model_copy(update={"dimensionless": False, "unit_id": uuid4()})
    unit = run.unit.model_copy(update={"conditions": [other]})
    (group,) = live.read(run.model_copy(update={"unit": unit})).fit.confirmations
    assert (group.natural, group.coded) == ({"Dose": Decimal(1)}, {})
    assert group.mean == 4
    assert group.prediction is group.inside is None
    assert group.reason == "factor_units_differ"


def test_a_log_forecast_keeps_its_estimate_when_an_endpoint_overflows(live):
    (group,) = live.read(live.run(4.0, dose="1000"), scale=Scale.LOG).fit.confirmations
    assert group.prediction is not None and math.isfinite(group.prediction.estimate)
    assert group.prediction.interval is group.inside is None
    assert group.reason == "prediction_out_of_bounds"


def test_a_stale_censored_result_is_left_out_like_any_stale_result(live):
    stale = live.run(5.0, **ABOVE_12, freshness="stale")
    exact = live.run(4.0, method="max:v1")

    (group,) = live.read(stale, exact).fit.confirmations
    assert _observed(group) == {stale.id: (None, "unknown"), exact.id: (4.0, "pass")}
    assert (group.m, group.units, group.mean, group.inside) == (1, 1, 4.0, True)
    assert group.reason is None

    (group,) = live.read(stale).fit.confirmations
    assert group.reason == "no_current_values"


@pytest.mark.parametrize(
    "second",
    [
        {"whole_plot_label": "W2"},
        {"whole_plot_label": None},
        {"block_label": "2"},
        {"dose": "2"},
    ],
    ids=["another whole plot", "no whole plot", "block", "level"],
)
def test_a_preparation_must_share_its_whole_plot_block_and_levels(live, second):
    def member(value, **changes):
        shared = {"replicate_kind": "grouped", "replicate_group": "P", "whole_plot_label": "W1"}
        return live.run(value, **{**shared, **changes})

    (group,) = live.read(member(4.0), member(6.0)).fit.confirmations
    assert (group.m, group.units, group.mean, group.inside) == (2, 1, 5.0, True)
    assert group.reason is None

    runs = [member(4.0), member(6.0, **second)]
    groups = live.read(*runs).fit.confirmations
    observed = {key: value for group in groups for key, value in _observed(group).items()}
    assert observed == {runs[0].id: (4.0, "pass"), runs[1].id: (6.0, "fail")}
    for group in groups:
        assert (group.units, group.mean, group.inside) == (None, None, None)
        assert group.prediction is None or group.prediction.interval is None
        assert group.reason == "replicate_group_inconsistent"


def test_the_digest_names_a_confirmation_runs_whole_plot(live):
    run = live.run(5.0, whole_plot_label="W1")
    moved = run.model_copy(update={"unit": run.unit.model_copy(update={"whole_plot_label": "W2"})})

    assert live.read(moved).inputs_digest != live.read(run).inputs_digest


@pytest.mark.parametrize(
    ("bounds", "observed", "meets"),
    [
        ({"lower": 0}, 0, True),
        ({"upper": 3}, 3, True),
        ({"upper": 3}, 4, False),
        ({"lower": 3, "upper": 4}, 2, False),
        ({"lower": 3, "upper": 4}, 5, False),
    ],
)
def test_original_limits_include_their_endpoints(bounds, observed, meets):
    limit = AnalysisPlanResponseLimit(response_id=uuid4(), **bounds)
    original = EffectsPredictionRead.model_construct(limit=limit)
    assert meets_original_limit(original, observed) is meets
