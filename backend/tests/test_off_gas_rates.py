"""Gas exchange rates, the RQ rules, and cumulative moles."""

import pytest

from app.services.balance.kernel.gas import composition_rates
from app.services.balance.kernel.gas_record import FlowSource, GasBasis, InletLine, Outlet
from app.services.balance.kernel.record import Series
from app.services.off_gas_rates import derived_gas_series, reported_mass_basis


def _calculate(hours, flow, outlet_o2, outlet_co2, *, volume=None):
    def readings(read):
        measured = [(hour, value) for hour in hours if (value := read(hour)) is not None]
        return Series([hour for hour, _ in measured], [value for _, value in measured])

    inlet = InletLine(
        "air",
        readings(flow),
        FlowSource.MEASURED,
        GasBasis.DRY,
        GasBasis.DRY,
        0.2095,
        0.0004,
        None,
        None,
    )
    outlet = Outlet(
        GasBasis.DRY, readings(outlet_o2), readings(outlet_co2), None, None, None, None, None
    )
    rate_at = iter(
        composition_rates([inlet], outlet, [hour for hour in hours if flow(hour) is not None])
    )
    rates = [None if flow(hour) is None else next(rate_at) for hour in hours]
    return {series.metric: series.points for series in derived_gas_series(hours, rates, volume)}


def test_dry_air_acceptance_and_working_volume():
    points = _calculate([0], lambda _: 5, lambda _: 0.198, lambda _: 0.011, volume=lambda _: 2)
    assert points["vessel_our"][0].value == pytest.approx(0.0586264, abs=1e-7)
    assert points["vessel_cer"][0].value == pytest.approx(0.0529374, abs=1e-7)
    assert points["rq"][0].value == pytest.approx(0.9029618, abs=1e-7)
    assert points["our"][0].value == pytest.approx(29.3132, abs=1e-4)
    assert points["cer"][0].value == pytest.approx(26.4687, abs=1e-4)


def test_rq_oxygen_drop_threshold():
    points = _calculate([0, 1], lambda _: 5, {0: 0.2091, 1: 0.209}.__getitem__, lambda _: 0.0004)
    hidden, visible = points["rq"]
    assert (hidden.value, hidden.reason) == (None, "oxygen_drop_below_threshold")
    assert visible.value == pytest.approx(-0.000400160064)
    assert visible.reason is None
    assert points["vessel_our"][0].value == pytest.approx(0.00252903226)
    assert "our" not in points


def test_cumulative_oxygen_and_carbon_dioxide_use_three_point_trapezoids():
    hours = [0, 2, 5]
    points = _calculate(hours, {0: 1, 2: 2, 5: 4}.__getitem__, lambda _: 0.1095, lambda _: 0.1004)
    for metric in ("o2_uptake_total", "co2_release_total"):
        assert [point.time_hours for point in points[metric]] == hours
        assert [point.value for point in points[metric]] == pytest.approx([0, 0.30, 1.20])


def test_cumulative_totals_are_unknown_after_missing_input():
    points = _calculate(
        [0, 1, 2], lambda hour: 5 if hour != 1 else None, lambda _: 0.198, lambda _: 0.011
    )
    assert [(point.value, point.reason) for point in points["o2_uptake_total"]] == [
        (0.0, None),
        (None, "input_unavailable"),
        (None, "cumulative_gap"),
    ]


@pytest.mark.parametrize(
    ("reported", "derived", "flagged"),
    [(1.10, 0.80, True), (0.95, 0.90, False), (1.10, None, False)],
)
def test_reported_rq_mass_basis(reported, derived, flagged):
    assert reported_mass_basis(reported, derived) is flagged
