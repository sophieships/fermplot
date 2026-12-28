"""Small paired draws checked independently with R's lm.fit and Student quantiles.

Independent R 4.4.2 check on starts 2, 6, 10, 12, and 108: fit each draw with ``lm.fit``,
compute leverage via ``hat(X, intercept=FALSE)``, use ``qt(.975, df)`` (6 residual df for
quadratics, 9 for main effects), and test B by projecting onto its column after removing
the intercept and A against the full-fit residual variance.
"""

import pytest

from scripts.study_calibration.regimes import measure, summarize, trials

pytestmark = pytest.mark.reference


def _report(arm):
    return summarize([measure(trials(i)[arm]) for i in (2, 6, 10, 12, 108)])


@pytest.mark.parametrize(
    ("arm", "calls", "means", "predictions", "passes"),
    [
        ("fixed", 2, 3, 5, 4),
        ("selected", 2, 2, 4, 4),
        ("raw", 2, 2, 5, 4),
        ("log", 2, 3, 5, 4),
        ("linear", 1, 4, 5, 4),
        ("curved", 1, 1, 5, 4),
        ("student", 1, 4, 4, 5),
    ],
)
def test_observed_rates_match_r(arm, calls, means, predictions, passes):
    rates = _report(arm)["rates"]
    for metric, count in (
        ("type_i", calls),
        ("confidence", means),
        ("prediction", predictions),
        ("confirmation_pass", passes),
    ):
        assert (rates[metric]["count"], rates[metric]["tested"]) == (count, 5)


def test_selected_corner_passes_the_limit_outside_its_prediction_interval():
    selected = measure(trials(2)["selected"])
    assert selected["setting"] == (-1, 1)
    assert selected["outcomes"]["prediction"] is False
    assert selected["outcomes"]["confirmation_pass"] is True


@pytest.mark.parametrize(
    ("arm", "rows", "judged", "passes", "fails", "unknown"),
    [("left", 10, 2, 2, 0, 0), ("right", 7, 1, 0, 1, 1)],
)
def test_censored_training_removes_whole_fits(arm, rows, judged, passes, fails, unknown):
    report = _report(arm)
    assert (report["censored_rows"], report["training_rows"]) == (rows, 60)
    rates = report["rates"]
    confirmations = rates["confirmation_pass"]
    assert (confirmations["withheld"], confirmations["unknown"]) == (3, unknown)
    assert (confirmations["count"], confirmations["failed"]) == (passes, fails)
    assert rates["type_i"]["tested"] == rates["confidence"]["tested"] == 2
    assert rates["prediction"]["tested"] == rates["confirmation_pass"]["tested"] == judged


@pytest.mark.parametrize(("arm", "index", "passed"), [("left", 33, False), ("right", 48, True)])
def test_unknown_confirmation_keeps_only_the_simulated_truth(arm, index, passed):
    outcomes = measure(trials(index)[arm])["outcomes"]
    assert outcomes["confidence"] is True
    assert outcomes["unknown"] is True
    assert outcomes["prediction"] is outcomes["confirmation_pass"] is None
    assert outcomes["latent_prediction"] is False
    assert outcomes["latent_pass"] is passed


def test_omitted_curvature_misses_even_without_a_diagnostic():
    rates = _report("curved")["rates"]
    assert rates["curvature"]["count"] == 2
    assert rates["lack_of_fit"]["count"] == 1
    quiet = rates["quiet_confidence"]
    assert (quiet["count"], quiet["tested"]) == (1, 2)


def test_tighter_coupling_loses_offset_support_before_rank():
    for arm, condition, support in (
        ("step_1", 10.03227, "untested"),
        ("step_0.1", 697.92626, "tested"),
        ("step_0.01", 69533.42833, "hidden_extrapolation"),
    ):
        result = _report(arm)
        assert result["condition"] == pytest.approx(condition)
        assert result["offset_support"] == support
        assert result["rates"]["type_i"]["count"] == 2
        assert result["rates"]["confidence"]["count"] == 4
        assert result["rates"]["prediction"]["count"] == 5
    singular = _report("step_0")["rates"]
    assert singular["refused"]["count"] == 5
    for key in ("type_i", "confidence", "prediction", "confirmation_pass"):
        assert singular[key]["tested"] == 0
        assert singular[key]["rate"] is singular[key]["wilson_95"] is None
