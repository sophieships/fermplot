"""Reference draws for the fixed sheet, grid selection and one confirmation."""

import pytest

from scripts.study_calibration.closed_loop import paired_start, summarize

pytestmark = pytest.mark.reference


def test_selected_setting_can_move_to_a_zero_product():
    paired = paired_start(38)
    for result in paired.values():
        assert result is not None
        assert result.setting == (0, -0.5, 0.5)
        assert result.forecast.estimate == pytest.approx(29.32130715689, abs=1e-9)
        assert result.observed == pytest.approx(30.68998726964, abs=1e-9)
    assert {k: r.regret for k, r in paired.items() if r is not None} == {
        0: 0.75,
        22: 0.5,
        48: 3.75,
    }
    assert summarize([paired[0]])["regret"] == {"tested": 1, "mean": 0.75, "mc_se": None}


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
