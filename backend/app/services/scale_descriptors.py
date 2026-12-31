"""Pure stirred-vessel scale descriptors from resolved run inputs."""

from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite, pi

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

    def velocity(flow: float, diameter: float, temperature: float, pressure: float) -> float:
        flow_m3_s = flow / 60_000
        reference_kelvin = float(reference.celsius + KELVIN_AT_ZERO_CELSIUS)
        flow_m3_s *= (temperature / reference_kelvin) * (float(reference.pascal) / pressure)
        return flow_m3_s / (pi * diameter**2 / 4)

    return _descriptor(
        "m/s",
        "no_temperature_channel",
        velocity,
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
    density: ScaleInput = _WATER_DENSITY,
    viscosity: ScaleInput = _WATER_VISCOSITY,
    impeller_count: int = 1,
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
        lambda rpm, diameter, power_number, density: (
            impeller_count * power_number * density * (rpm / 60) ** 3 * diameter**5
        ),
        rpm=agitation,
        diameter=impeller,
        power_number=power_number,
        density=density,
    )
    watts = power.value
    power_per_volume = ScaleDescriptor(unit="W/m³", reason=power.reason)
    if watts is not None:
        power_per_volume = _descriptor(
            "W/m³",
            "no_working_volume",
            lambda power, volume: power / (volume / 1000),
            power=ScaleInput(value=watts, unit="W", source="derived_power"),
            volume=volume_at_agitation,
        )

    return RunScaleDescriptors(
        power=power,
        power_per_volume=power_per_volume,
        tip_speed=_descriptor(
            "m/s",
            "no_agitation_channel",
            lambda rpm, diameter: pi * (rpm / 60) * diameter,
            rpm=agitation,
            diameter=impeller,
        ),
        vvm=_descriptor(
            "vvm",
            "no_gas_flow_channel" if airflow is None else "no_working_volume",
            lambda flow, volume: flow / volume,
            flow=airflow[0] if airflow is not None else None,
            volume=volume_at_airflow,
        ),
        superficial_gas_velocity=_superficial_gas_velocity(
            geometry.tank_diameter, airflow, temperature, pressure
        ),
        reynolds_number=_descriptor(
            "1",
            "no_agitation_channel",
            lambda rpm, diameter, density, viscosity: (
                density * (rpm / 60) * diameter**2 / viscosity
            ),
            rpm=agitation,
            diameter=impeller,
            density=density,
            viscosity=viscosity,
        ),
    )
