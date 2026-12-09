"""Freshwater oxygen saturation and quasi-steady oxygen transfer."""

from dataclasses import dataclass
from enum import StrEnum
from math import exp, isclose, isfinite, ulp

from app.core.composition import FormulaKind, molar_mass, read_formula

AIR_OXYGEN_FRACTION = 0.2095
MIN_PRESSURE_ATM = 0.5
MAX_PRESSURE_ATM = 2.0
OXYGEN_MOLAR_MASS = molar_mass(read_formula("O2", FormulaKind.MOLECULAR))


class OxygenTransferRefusal(StrEnum):
    """Why a calibrated transfer estimate is unavailable."""

    CALIBRATION_MISSING = "do_calibration_missing"
    CALIBRATION_OUT_OF_RANGE = "do_calibration_out_of_range"
    DO_INTERVAL_UNAVAILABLE = "do_interval_unavailable"
    DRIVING_FRACTION_BELOW_THRESHOLD = "driving_fraction_below_threshold"
    DO_NOT_QUASI_STEADY = "do_not_quasi_steady"
    INVALID_GAS_INPUT = "invalid_gas_input"


@dataclass(frozen=True, slots=True)
class OxygenTransfer:
    """Oxygen transfer capacity in mmol/(L·h) and its coefficient in 1/h."""

    capacity: float
    kla: float


def water_vapor_pressure_atm(temperature_c: float) -> float:
    """Return the saturation vapor pressure of water in atm using USGS equation (11)."""
    kelvin = temperature_c + 273.15
    return exp(11.8571 - 3840.70 / kelvin - 216961 / kelvin**2)


def freshwater_saturation_mg_per_l(
    temperature_c: float, pressure_atm: float, oxygen_fraction: float = AIR_OXYGEN_FRACTION
) -> float | None:
    """Return freshwater saturation for the declared dry gas blend in the supported range."""
    if not (
        0 <= temperature_c <= 40
        and MIN_PRESSURE_ATM <= pressure_atm <= MAX_PRESSURE_ATM
        and 0 < oxygen_fraction <= 1
    ):
        return None
    kelvin = temperature_c + 273.15
    at_one_atm = exp(
        -139.34411
        + 1.575701e5 / kelvin
        - 6.642308e7 / kelvin**2
        + 1.243800e10 / kelvin**3
        - 8.621949e11 / kelvin**4
    )
    vapor = water_vapor_pressure_atm(temperature_c)
    theta = 0.000975 - 1.426e-5 * temperature_c + 6.436e-8 * temperature_c**2
    pressure_factor = (
        (pressure_atm - vapor) * (1 - theta * pressure_atm) / ((1 - vapor) * (1 - theta))
    )
    return at_one_atm * pressure_factor * (oxygen_fraction / AIR_OXYGEN_FRACTION)


def oxygen_transfer(
    our: float,
    outlet_calibration_partial_pressure_ratio: float,
    do_percent: float,
    do_change_percent_per_hour: float,
    saturation_mmol_per_l: float,
) -> OxygenTransfer | OxygenTransferRefusal:
    """Resolve both estimates from volumetric OUR and an interval of calibrated DO."""
    driving_fraction = outlet_calibration_partial_pressure_ratio - do_percent / 100
    if not isfinite(driving_fraction):
        return OxygenTransferRefusal.INVALID_GAS_INPUT
    if driving_fraction < 0.05 and not isclose(driving_fraction, 0.05, rel_tol=0, abs_tol=ulp(1.0)):
        return OxygenTransferRefusal.DRIVING_FRACTION_BELOW_THRESHOLD
    accumulation = abs(do_change_percent_per_hour) / 100 * saturation_mmol_per_l
    if accumulation > 0.05 * our:
        return OxygenTransferRefusal.DO_NOT_QUASI_STEADY
    capacity = our / driving_fraction
    kla = capacity / saturation_mmol_per_l
    if not (isfinite(capacity) and isfinite(kla)):
        return OxygenTransferRefusal.INVALID_GAS_INPUT
    return OxygenTransfer(capacity, kla)
