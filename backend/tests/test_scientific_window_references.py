"""Hand-derived references for observation selection and time integration."""

from dataclasses import replace

import pytest
from test_scientific_methods import (
    EVENT_WINDOW,
    PHASE,
    PHASE_WINDOW,
    _at_event,
    _input,
    _obs,
    _rate_spec,
    _spec,
    _timed,
)

from app.services.balance.kernel import Channel, Series, cumulative_from_rate
from app.services.observation_accounting import RateObservationAccounting
from app.services.scientific_methods import (
    RateScalarResult,
    ResolvedInterval,
    evaluate,
)

pytestmark = pytest.mark.reference


def test_irregular_clock_distinguishes_integrated_area_from_observation_mean():
    points = [(0, 0), (1, 10), (10, 10)]
    mean = evaluate(_spec("sample_mean:v1"), _input(_timed(points)))
    area = cumulative_from_rate(
        Series.from_points(points), max_bracket_gap_hours=9, channel=Channel.DELIVERED
    )
    assert mean.value == pytest.approx(6.666666666666667)
    assert isinstance(area, Series)
    assert area.values == (0, 5, 95)


def test_phase_growth_recovers_a_two_hour_doubling_time_on_irregular_readings():
    points = [(0, 9), (2, 0.5), (3, 0), (4, 1), (8, 4), (10, 8), (11, 2)]
    result = evaluate(
        _rate_spec("log_linear", window=PHASE_WINDOW),
        _input(_timed(points), window_instance=ResolvedInterval(PHASE, 2, 10)),
    )
    assert isinstance(result, RateScalarResult)
    assert isinstance(result.accounting, RateObservationAccounting)
    assert result.value == pytest.approx(0.34657359027997265, abs=1e-14)
    assert result.fit.r_squared == pytest.approx(1)
    assert (result.fit.n, result.fit.actual_start_hours, result.fit.actual_end_hours) == (4, 2, 10)
    assert (result.accounting.outside_window, result.accounting.nonpositive) == (2, 1)


def test_prior_event_preserves_the_upper_range_exceedance_at_the_event():
    spec = _spec(
        "event_value:v1",
        source_kind="assay_results",
        window=EVENT_WINDOW,
        parameters={"selection": "prior", "tolerance_hours": 2},
    )
    result = evaluate(
        spec,
        _at_event(
            6,
            _obs("measured", 3.5, 4),
            replace(_obs("below", 0.1, 5), censoring="left"),
            replace(_obs("above", 10, 6), censoring="right"),
            _obs("later", 4, 6.25),
        ),
    )
    assert (result.value, result.time_hours, result.distance_hours) == (None, 6, 0)
    assert (result.reason, result.censoring, result.reporting_limit) == (
        "result_censored",
        "right",
        10,
    )
    assert result.origin_ids == ("above",)
    assert (result.accounting.missing_value, result.accounting.outside_window) == (2, 1)
