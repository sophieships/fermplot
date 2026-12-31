"""Pure stirred-vessel scale descriptors from resolved run inputs."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from math import isfinite, pi

import numpy as np
from numpy.typing import NDArray

from app.core.gas_references import KELVIN_AT_ZERO_CELSIUS, STANDARD_ATMOSPHERE_PA, GasReference
from app.schemas.vessels import RunScaleDescriptors, ScaleDescriptor, ScaleInput, ScaleReason

_WATER_DENSITY = ScaleInput(value=1000, unit="kg/m³", source="water_default")
_WATER_VISCOSITY = ScaleInput(value=0.001, unit="Pa·s", source="water_default")
_VESSEL_PRESSURE = ScaleInput(
    value=STANDARD_ATMOSPHERE_PA, unit="Pa", source="assumed_atmospheric_pressure"
)


@dataclass(frozen=True)
class VesselGeometry:
    """Diameters in meters and the optional ungassed power number."""

    impeller_diameter: ScaleInput
    tank_diameter: ScaleInput
    power_number: ScaleInput | None


def _descriptor(
    unit: str, reason: ScaleReason, formula: Callable[..., float], **inputs: ScaleInput | None
) -> ScaleDescriptor:
    if any(item is None for item in inputs.values()):
        return ScaleDescriptor(unit=unit, reason=reason)
    resolved = {name: item for name, item in inputs.items() if item is not None}
    try:
        value = formula(**{name: item.value for name, item in resolved.items()})
    except (OverflowError, ZeroDivisionError):
        return ScaleDescriptor(unit=unit, reason="nonfinite_result", inputs=resolved)
    if not isfinite(value):
        return ScaleDescriptor(unit=unit, reason="nonfinite_result", inputs=resolved)
    return ScaleDescriptor(unit=unit, value=value, inputs=resolved)


type _Array = NDArray[np.float64]


def tip_speed[T: (float, _Array)](rpm: T, diameter: float) -> T:
    return pi * (rpm / 60) * diameter


def ungassed_power[T: (float, _Array)](
    rpm: T, diameter: float, power_number: float, density: T, *, count: int = 1
) -> T:
    return count * power_number * density * (rpm / 60) ** 3 * diameter**5


def power_density[T: (float, _Array)](power: T, volume: T) -> T:
    return power / (volume / 1000)


def reynolds[T: (float, _Array)](rpm: T, diameter: float, density: T, viscosity: T) -> T:
    return density * (rpm / 60) * diameter**2 / viscosity


def gas_per_volume[T: (float, _Array)](flow: T, volume: T) -> T:
    return flow / volume


def gas_velocity[T: (float, _Array)](
    flow: T, diameter: float, temperature: T, pressure: float, *, reference: GasReference
) -> T:
    reference_kelvin = float(reference.celsius + KELVIN_AT_ZERO_CELSIUS)
    rate = flow / 60_000 * ((temperature / reference_kelvin) * (float(reference.pascal) / pressure))
    return rate / (pi * diameter**2 / 4)


def _superficial_gas_velocity(
    diameter: ScaleInput,
    airflow: tuple[ScaleInput, GasReference] | None,
    temperature: ScaleInput | None,
    pressure: ScaleInput | None,
) -> ScaleDescriptor:
    if airflow is None:
        return ScaleDescriptor(unit="m/s", reason="no_gas_flow_channel")
    if pressure is None:
        return ScaleDescriptor(unit="m/s", reason="no_pressure")
    flow, reference = airflow

    return _descriptor(
        "m/s",
        "no_temperature_channel",
        partial(gas_velocity, reference=reference),
        flow=flow,
        diameter=diameter,
        temperature=temperature,
        pressure=pressure,
    )


def derive_scale_descriptors(
    geometry: VesselGeometry | None,
    *,
    agitation: ScaleInput | None = None,
    airflow: tuple[ScaleInput, GasReference] | None = None,
    temperature: ScaleInput | None = None,
    volume_at_agitation: ScaleInput | None = None,
    volume_at_airflow: ScaleInput | None = None,
    pressure: ScaleInput | None = _VESSEL_PRESSURE,
) -> RunScaleDescriptors:
    """Evaluate from RPM, airflow in L/min, temperature in kelvins and working volumes in liters."""
    if geometry is None:
        return RunScaleDescriptors(
            power=ScaleDescriptor(unit="W", reason="no_vessel"),
            power_per_volume=ScaleDescriptor(unit="W/m³", reason="no_vessel"),
            tip_speed=ScaleDescriptor(unit="m/s", reason="no_vessel"),
            vvm=ScaleDescriptor(unit="vvm", reason="no_vessel"),
            superficial_gas_velocity=ScaleDescriptor(unit="m/s", reason="no_vessel"),
            reynolds_number=ScaleDescriptor(unit="1", reason="no_vessel"),
        )
    impeller = geometry.impeller_diameter
    power_number = geometry.power_number
    power = _descriptor(
        "W",
        "no_agitation_channel" if agitation is None else "no_power_number",
        ungassed_power,
        rpm=agitation,
        diameter=impeller,
        power_number=power_number,
        density=_WATER_DENSITY,
    )
    watts = power.value
    power_per_volume = ScaleDescriptor(unit="W/m³", reason=power.reason)
    if watts is not None:
        power_per_volume = _descriptor(
            "W/m³",
            "no_working_volume",
            power_density,
            power=ScaleInput(value=watts, unit="W", source="derived_power"),
            volume=volume_at_agitation,
        )

    return RunScaleDescriptors(
        power=power,
        power_per_volume=power_per_volume,
        tip_speed=_descriptor(
            "m/s",
            "no_agitation_channel",
            tip_speed,
            rpm=agitation,
            diameter=impeller,
        ),
        vvm=_descriptor(
            "vvm",
            "no_gas_flow_channel" if airflow is None else "no_working_volume",
            gas_per_volume,
            flow=airflow[0] if airflow is not None else None,
            volume=volume_at_airflow,
        ),
        superficial_gas_velocity=_superficial_gas_velocity(
            geometry.tank_diameter, airflow, temperature, pressure
        ),
        reynolds_number=_descriptor(
            "1",
            "no_agitation_channel",
            reynolds,
            rpm=agitation,
            diameter=impeller,
            density=_WATER_DENSITY,
            viscosity=_WATER_VISCOSITY,
        ),
    )
