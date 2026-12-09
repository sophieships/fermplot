"""Literal equipment and geometric scale references for the pure calculations."""

import pytest

from app.core.gas_references import GAS_REFERENCES
from app.schemas.vessels import ScaleInput
from app.services.scale_descriptors import VesselGeometry, derive_scale_descriptors

NORMAL_FLOW = next(
    reference for reference in GAS_REFERENCES if reference.symbol == "NL/min 0°C 1 atm"
)


def _input(value, unit):
    return ScaleInput(value=value, unit=unit, source="reference")


def _reference(impeller, tank, rpm, liters):
    volume = _input(liters, "L")
    return derive_scale_descriptors(
        VesselGeometry(_input(impeller, "m"), _input(tank, "m"), _input(5.0, "1")),
        agitation=_input(rpm, "RPM"),
        airflow=(_input(2.0, "L/min"), NORMAL_FLOW),
        temperature=_input(273.15, "K"),
        volume_at_agitation=volume,
        volume_at_airflow=volume,
    )


def test_rushton_water_reference():
    result = _reference(0.06, 0.13, 800, 2)
    assert result.power.value == pytest.approx(9.2160)
    assert result.power_per_volume.value == pytest.approx(4608)
    assert result.tip_speed.value == pytest.approx(2.5133, abs=0.00005)
    assert result.reynolds_number.value == pytest.approx(48000)
    assert result.vvm.value == 1.0
    assert result.superficial_gas_velocity.value == pytest.approx(0.0025, abs=0.00005)
    assert result.power.inputs["density"].value == 1000
    assert result.reynolds_number.inputs["viscosity"].value == 0.001


def test_oldshue_geometrically_similar_vessels():
    small = _reference(0.06, 0.13, 800, 2)
    equal_pv = _reference(0.30, 0.65, 273.5961514683, 250)
    assert equal_pv.power_per_volume.value == pytest.approx(4608)
    assert equal_pv.power.inputs["rpm"].value / 800 == pytest.approx(0.3420, abs=0.00005)
    assert equal_pv.tip_speed.value / small.tip_speed.value == pytest.approx(1.7100, abs=0.00005)
    assert equal_pv.reynolds_number.value / small.reynolds_number.value == pytest.approx(
        8.5499, abs=0.00005
    )
    equal_tip = _reference(0.30, 0.65, 160, 250)
    assert equal_tip.tip_speed.value == pytest.approx(2.5133, abs=0.00005)
    assert equal_tip.tip_speed.inputs["rpm"].value / 800 == pytest.approx(0.2000)
    assert equal_tip.power_per_volume.value / small.power_per_volume.value == pytest.approx(0.2000)


def test_missing_inputs_disable_only_dependent_descriptors():
    geometry = VesselGeometry(_input(0.06, "m"), _input(0.13, "m"), None)
    result = derive_scale_descriptors(geometry, agitation=_input(0, "RPM"))
    assert result.power.reason == "no_power_number"
    assert result.power_per_volume.reason == "no_power_number"
    assert result.tip_speed.value == result.reynolds_number.value == 0
    assert result.vvm.reason == result.superficial_gas_velocity.reason == "no_gas_flow_channel"
    result = derive_scale_descriptors(
        geometry, airflow=(_input(0, "L/min"), NORMAL_FLOW), temperature=_input(273.15, "K")
    )
    assert result.tip_speed.reason == result.power.reason == "no_agitation_channel"
    assert result.vvm.reason == "no_working_volume"
    assert result.superficial_gas_velocity.value == 0
