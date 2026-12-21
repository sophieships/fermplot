"""Gas exchange rates, the RQ rules, and cumulative moles."""

import pytest

from app.services.balance.kernel import (
    FlowSource,
    GasBasis,
    InletLine,
    Outlet,
    Series,
    composition_rates,
)
from app.services.off_gas_rates import derived_gas_series, reported_mass_basis

DRY, WET = GasBasis.DRY, GasBasis.WET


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


@pytest.mark.reference
@pytest.mark.parametrize(
    ("inlet_basis", "outlet_basis", "outlet_flow_basis"),
    [(DRY, DRY, DRY), (WET, DRY, DRY), (DRY, WET, WET), (WET, WET, DRY)],
)
def test_rq_uses_the_dry_oxygen_drop_across_wet_and_dry_streams(
    inlet_basis, outlet_basis, outlet_flow_basis
):
    hours = [0, 1]
    air = InletLine(
        "air", Series(hours, [1, 1]), FlowSource.MEASURED, DRY, DRY, 0.17, 0.001, None, None
    )
    blend = InletLine(
        "blend",
        Series(hours, [5, 5] if inlet_basis == WET else [4, 4]),
        FlowSource.MEASURED,
        inlet_basis,
        inlet_basis,
        0.176 if inlet_basis == WET else 0.22,
        0.0008 if inlet_basis == WET else 0.001,
        None,
        Series(hours, [0.20, 0.20]) if inlet_basis == WET else None,
    )
    outlet = Outlet(
        outlet_basis,
        Series(hours, [0.18864, 0.18846] if outlet_basis == WET else [0.2096, 0.2094]),
        Series(hours, [0.00126, 0.00144] if outlet_basis == WET else [0.0014, 0.0016]),
        Series(hours, [5 / 0.9, 5 / 0.9] if outlet_flow_basis == WET else [5, 5]),
        outlet_flow_basis,
        None,
        None,
        Series(hours, [0.10, 0.10]) if outlet_basis == WET else None,
    )

    rates = composition_rates([air, blend], outlet, hours)
    points = {series.metric: series.points for series in derived_gas_series(hours, rates, None)}

    for metric in ("vessel_our", "vessel_cer"):
        assert [point.value for point in points[metric]] == pytest.approx([0.002, 0.003])
    hidden, visible = points["rq"]
    assert (hidden.value, hidden.reason) == (None, "oxygen_drop_below_threshold")
    assert (visible.value, visible.reason) == (pytest.approx(1.0), None)


def test_rq_is_withheld_when_wet_oxygen_cannot_be_converted_to_dry():
    inlet = InletLine(
        "air", Series([0], [5]), FlowSource.MEASURED, DRY, DRY, 0.21, 0.001, None, None
    )
    outlet = Outlet(
        WET, Series([0], [0.18]), Series([0], [0.01]), Series([0], [5]), WET, None, None, None
    )
    rates = composition_rates([inlet], outlet, [0])

    points = {series.metric: series.points[0] for series in derived_gas_series([0], rates, None)}

    assert points["vessel_our"].value == pytest.approx(0.15)
    assert points["vessel_cer"].value == pytest.approx(0.045)
    assert (points["rq"].value, points["rq"].reason) == (None, "gas_basis_unresolved")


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
