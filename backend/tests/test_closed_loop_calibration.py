"""Reference draws for the fixed sheet, grid selection and one confirmation.

Independent R check repeats ``lm.fit`` on the 15-run Box-Behnken training draws for starts
1, 3, 4, and 38 (start 38 selects ``(0, -0.5, 0.5)`` with observed ``30.689987``; under
``22 ABC`` four starts yield 3 acceptances, 1 failure, 1 lower-bound hit, 2 two-sided hits,
mean regret ``1.833333`` with MC SE ``0.666667``, and 63 total slots).
"""

from dataclasses import replace

import pytest

from scripts.study_calibration.closed_loop import paired_start, score, summarize

pytestmark = pytest.mark.reference


def test_selected_setting_can_move_to_a_zero_product():
    paired = paired_start(38)
    for result in paired.values():
        assert result is not None
        assert result.setting == (0, -0.5, 0.5)
        assert result.forecast.estimate == pytest.approx(29.32130715689, abs=1e-9)
        assert result.forecast.one_sided[0] == pytest.approx(28.13700449030, abs=1e-9)
        assert result.forecast.interval == pytest.approx((27.77891144495, 30.86370286884), abs=1e-9)
        assert result.observed == pytest.approx(30.68998726964, abs=1e-9)
    assert {k: r.regret for k, r in paired.items() if r is not None} == {
        0: 0.75,
        22: 0.5,
        48: 3.75,
    }
    assert summarize([paired[0]])["regret"] == {"tested": 1, "mean": 0.75, "mc_se": None}


@pytest.mark.parametrize(
    ("start", "interval"),
    [
        (1, (26.94791309455, 32.88820708124)),
        (27, (26.27991234003, 33.28535181122)),
    ],
)
def test_selected_forecast_matches_an_independent_r_enumeration(start, interval):
    result = paired_start(start)[22]
    assert result is not None
    assert result.setting == (0.5, -0.5, 0.5)
    assert result.forecast.interval == pytest.approx(interval, abs=1e-9)
    assert result.regret == 2.5


def test_failed_confirmation_can_fall_below_both_prediction_bounds():
    result = paired_start(4)[22]
    assert result is not None
    assert result.setting == (0.5, -0.5, 0.5)
    assert result.forecast.one_sided[0] == pytest.approx(28.40777993843, abs=1e-9)
    assert result.forecast.interval == pytest.approx((27.71853094432, 33.65606425755), abs=1e-9)
    assert result.observed == pytest.approx(26.77738033754, abs=1e-9)
    outcomes = score(result)
    assert outcomes["failure_given_acceptance"] is True
    assert outcomes["lower_coverage"] is outcomes["two_sided_coverage"] is False


def test_observed_minimum_and_prediction_endpoints_are_inclusive():
    result = paired_start(1)[22]
    assert result is not None
    at_minimum = score(replace(result, observed=27))
    assert at_minimum["false_acceptance"] is at_minimum["failure_given_acceptance"] is False
    at_lower = score(replace(result, observed=result.forecast.one_sided[0]))
    assert at_lower["lower_coverage"] is True
    for endpoint in result.forecast.interval:
        assert score(replace(result, observed=endpoint))["two_sided_coverage"] is True


def test_failure_coverage_and_regret_use_their_own_denominators():
    report = summarize([paired_start(i)[22] for i in (1, 3, 4, 38)])
    rates = report["rates"]
    assert rates["abstained"]["count"] == 1
    assert rates["accepted"]["count"] == 3
    assert rates["false_acceptance"]["tested"] == 4
    assert rates["false_acceptance"]["rate"] == 0.25
    conditional = rates["failure_given_acceptance"]
    assert conditional["tested"] == 3 and conditional["rate"] == pytest.approx(0.3333333333)
    assert conditional["wilson_95"] == pytest.approx([0.061492, 0.792340], abs=1e-6)
    assert rates["lower_coverage"]["tested"] == rates["two_sided_coverage"]["tested"] == 3
    assert rates["lower_coverage"]["count"] == 1
    assert rates["two_sided_coverage"]["count"] == 2
    assert report["regret"] == pytest.approx(
        {"tested": 3, "mean": 1.8333333333, "mc_se": 0.6666666667}
    )
    assert report["slots_spent"] == 63


def test_no_qualified_point_costs_fifteen_slots_and_leaves_conditional_rates_empty():
    report = summarize([paired_start(3)[0]])
    rates = report["rates"]
    assert rates["abstained"]["rate"] == 1
    assert rates["false_acceptance"]["rate"] == 0
    for name in ("failure_given_acceptance", "lower_coverage", "two_sided_coverage"):
        assert rates[name]["tested"] == 0
        assert rates[name]["rate"] is rates[name]["wilson_95"] is None
    assert report["regret"] == {"tested": 0, "mean": None, "mc_se": None}
    assert report["slots_spent"] == 15
