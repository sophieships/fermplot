"""Reference cases for freshwater saturation and quasi-steady oxygen transfer."""

from itertools import pairwise
from math import nan
from statistics import mean

import pytest
from scipy.optimize import brentq

from app.core.oxygen_transfer import (
    OXYGEN_MOLAR_MASS,
    OxygenTransfer,
    freshwater_saturation_mg_per_l,
    oxygen_transfer,
)
from app.schemas.do_calibration import DOCalibrationDeclare
from app.services.off_gas_rates import derived_gas_series, oxygen_transfer_series
from app.services.reactor_gas import composition_rates
from app.services.reactor_gas_record import FlowSource, GasBasis, InletLine, Outlet
from app.services.reactor_record import Series
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.chemistry import INLET_FLOW_COLUMN, NORMAL_FLOW
from scripts.synth_data.organisms.core import o2_saturation_mmol_per_l, reporting_grid_rows
from scripts.synth_data.organisms.yeast_ethanol import simulate_clean


@pytest.mark.core
def test_oxygen_transfer_at_the_reference_calibration():
    saturation = freshwater_saturation_mg_per_l(37, 1)
    assert saturation == pytest.approx(6.7270, abs=0.00005)
    assert saturation is not None
    mmol_per_l = saturation / OXYGEN_MOLAR_MASS
    assert mmol_per_l == pytest.approx(0.21023, abs=0.000005)

    transfer = oxygen_transfer(50, 0.1980 / 0.2095, 30, 0, mmol_per_l)
    assert isinstance(transfer, OxygenTransfer)
    assert 50 / transfer.capacity == pytest.approx(0.64511, abs=0.000005)
    assert transfer.capacity == pytest.approx(77.506, abs=0.0005)
    assert transfer.kla == pytest.approx(368.67, abs=0.005)
    assert (
        oxygen_transfer(50, 0.1980 / 0.2095, 93, 0, mmol_per_l)
        == "driving_fraction_below_threshold"
    )


@pytest.mark.parametrize(
    ("temperature", "pressure", "expected"),
    [
        (25, 1, 8.2635),
        (30, 1, 7.5588),
        (37, 1.1, 7.4437),
        (37, 1.5, 10.3098),
        (0, 0.5, 7.2696),
        (40, 1, 6.4127),
    ],
)
def test_freshwater_saturation(temperature, pressure, expected):
    assert freshwater_saturation_mg_per_l(temperature, pressure) == pytest.approx(
        expected, abs=0.00005
    )


@pytest.mark.parametrize(
    ("temperature", "pressure"),
    [(-0.01, 1), (40.01, 1), (37, 0.49), (37, 2.01), (nan, 1)],
)
def test_saturation_refuses_out_of_range_conditions(temperature, pressure):
    assert freshwater_saturation_mg_per_l(temperature, pressure) is None


@pytest.mark.parametrize("do_change", [-101, 101])
def test_oxygen_transfer_refuses_fast_do_changes_in_either_direction(do_change):
    assert oxygen_transfer(4, 1, 30, do_change, 0.2) == "do_not_quasi_steady"


def test_oxygen_transfer_accepts_both_thresholds_at_equality():
    result = oxygen_transfer(4, 1, 95, 100, 0.2)
    assert isinstance(result, OxygenTransfer)
    assert result.capacity == pytest.approx(80)
    assert result.kla == pytest.approx(400)


def test_recovers_generator_kla_over_a_yeast_run(record_property):
    recipe = RunRecipe(
        seed=42, duration_h=12, dt_h=0.2, inoculum_density=4, temperature_c=30, feed_start_h=4
    )
    simulation = simulate_clean(recipe)
    rows = reporting_grid_rows(simulation.rows, recipe.dt_h)
    hours = [row["Time (h)"] for row in rows]
    dry_o2 = [row["O2 (%)"] / 100 for row in rows]
    inlet = InletLine(
        "air",
        Series(hours, [row[INLET_FLOW_COLUMN] * float(NORMAL_FLOW.factor) for row in rows]),
        FlowSource.MEASURED,
        GasBasis.DRY,
        GasBasis.DRY,
        Series(hours, [row["Inlet O2 Fraction"] for row in rows]),
        0.0004,
        None,
        None,
    )
    outlet = Outlet(
        GasBasis.DRY,
        Series(hours, dry_o2),
        Series(hours, [row["CO2 (%)"] / 100 for row in rows]),
        None,
        None,
        None,
        None,
        None,
    )
    volumes = {row["Time (h)"]: row["Vessel Volume (L)"] for row in rows}
    gas = derived_gas_series(hours, composition_rates([inlet], outlet, hours), volumes.get)
    our = next(item.points for item in gas if item.metric == "our")

    generator_saturation = o2_saturation_mmol_per_l(30, 0.2095)

    def saturation_difference(temperature):
        concentration = freshwater_saturation_mg_per_l(temperature, 1)
        assert concentration is not None
        return concentration / OXYGEN_MOLAR_MASS - generator_saturation

    # Match the simulator's calibration concentration without changing its dry air basis.
    calibration = DOCalibrationDeclare(
        temperature_c=brentq(saturation_difference, 29, 31), pressure_atm=1
    )
    do_offset = rows[0]["DO (%)"] - 100
    temperature_offset = (
        mean(row["Temperature (C)"] for row in simulation.rows)
        - simulation.recorded_conditions["temperature_c"]
    )
    calibrated_do = {
        row["Time (h)"]: (row["DO (%)"] - do_offset)
        * o2_saturation_mmol_per_l(row["Temperature (C)"] - temperature_offset, 0.2095)
        / generator_saturation
        for row in rows
    }
    intervals = {
        (left, right): (
            calibrated_do[right],
            (calibrated_do[right] - calibrated_do[left]) / (right - left),
        )
        for left, right in pairwise(hours)
    }
    derived = oxygen_transfer_series(
        hours,
        our,
        dry_o2,
        lambda left, right: intervals.get((left, right)),
        calibration,
        frozenset(),
    )
    kla = next(item.points for item in derived if item.metric == "kla")
    errors = [
        (abs(point.value / row["kLa (1/h)"] - 1), point.time_hours)
        for point, row in zip(kla, rows, strict=True)
        if point.value is not None
    ]
    assert len(errors) / len(rows) > 0.9
    worst, hour = max(errors)
    record_property("generator_kla_worst_relative_error", worst)
    record_property("generator_kla_worst_error_hour", hour)
    record_property("generator_kla_compared_points", len(errors))
    # The generator uses inlet oxygen for saturation while the estimate uses the well-mixed outlet.
    assert worst <= 0.15, f"{worst:.2%} at {hour:g} h"
