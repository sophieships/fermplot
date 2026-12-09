"""Exact gas reference states and classification of source flow spellings."""

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from app.core.quantity_kinds import GAS_FLOW_KINDS

MOLAR_FLOW_ROOT = "mol/h"
GAS_CHECK_VERSION = 2
MEASURED_GAS_FLOW_KINDS = GAS_FLOW_KINDS - {"inlet_gas_flow_setpoint"}
KELVIN_AT_ZERO_CELSIUS = Fraction("273.15")
STANDARD_ATMOSPHERE_PA = 101_325

_TimeBase = Literal["min", "h"]
_GAS_CONSTANT = Fraction("8.314462618")
_PASCALS_PER_UNIT = {
    "pa": 1,
    "kpa": 1_000,
    "bar": 100_000,
    "mbar": 100,
    "atm": STANDARD_ATMOSPHERE_PA,
}
_LITERS_PER_VOLUME = {
    "l": Fraction(1),
    "ml": Fraction(1, 1_000),
    "cc": Fraction(1, 1_000),
    "nl": Fraction(1, 1_000_000_000),
    "m³": Fraction(1_000),
    "m^3": Fraction(1_000),
    "m3": Fraction(1_000),
}
_SETPOINT_TOKEN = re.compile(r"(?:^|[\W_])(?:set[\s_-]*point|sp)(?=$|[\W_])", re.IGNORECASE)
_FLOW_SPELLING = re.compile(
    r"(?:[NSs]?(?P<volume>[mn]?[Ll]|(?i:cc)|m(?:³|\^?3))\s*/\s*"
    r"(?P<time>(?i:min|minute|h|hr|hour))|(?P<abbreviation>[NSs]?(?i:lp[hm])|(?i:sccm)))"
    r"(?P<conditions>(?:\s|[@(]).*)?"
)
_CONDITION_SEPARATOR = re.compile(r"\s*,\s*|\s+(?=[+-]?[0-9])")
_CONDITION = re.compile(
    r"(?P<value>[+-]?[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>°?\s*[cfk]|pa|kpa|bar|mbar|atm)"
)


@dataclass(frozen=True)
class GasReference:
    """One registered gas volume rate and its exact factor to moles per hour."""

    symbol: str
    per: _TimeBase
    celsius: Fraction
    pascal: Fraction
    factor: Fraction


def _reference(
    prefix: str, per: _TimeBase, temperature: str, pressure: int, pressure_unit: str
) -> GasReference:
    celsius = Fraction(temperature)
    pascal = Fraction(pressure * _PASCALS_PER_UNIT[pressure_unit.casefold()])
    liters_per_hour = 60 if per == "min" else 1
    factor = pascal * liters_per_hour / (1_000 * _GAS_CONSTANT * (KELVIN_AT_ZERO_CELSIUS + celsius))
    return GasReference(
        f"{prefix}/{per} {temperature}°C {pressure} {pressure_unit}", per, celsius, pascal, factor
    )


GAS_REFERENCES: tuple[GasReference, ...] = tuple(
    _reference(prefix, per, temperature, pressure, pressure_unit)
    for prefix, temperature, pressure, pressure_unit in (
        ("NL", "0", 1, "atm"),
        ("SL", "20", 1, "atm"),
        ("SL", "21.1", 1, "atm"),
        ("SL", "25", 1, "atm"),
        ("SL", "20", 100, "kPa"),
    )
    for per in ("min", "h")
)
ADMITTED_MOLAR_FLOW_SYMBOLS = frozenset({MOLAR_FLOW_ROOT, *(ref.symbol for ref in GAS_REFERENCES)})


@dataclass(frozen=True)
class GasVolumeSpelling:
    """Scale, time base, and any reference conditions stated in a flow spelling."""

    liters_per_volume: Fraction
    per: _TimeBase
    celsius: Fraction | None
    pascal: Fraction | None


def _reference_conditions(text: str) -> tuple[Fraction | None, Fraction | None] | None:
    celsius = pascal = None
    if not text:
        return celsius, pascal
    text = re.sub(r"^(?:@|at\s+)\s*", "", text)
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    for part in _CONDITION_SEPARATOR.split(text, maxsplit=1):
        match = _CONDITION.fullmatch(part)
        if match is None:
            return None
        value = Fraction(match["value"])
        unit = match["unit"].removeprefix("°").strip()
        if unit in _PASCALS_PER_UNIT:
            if pascal is not None:
                return None
            pascal = value * _PASCALS_PER_UNIT[unit]
        else:
            if celsius is not None:
                return None
            if unit == "k":
                value -= KELVIN_AT_ZERO_CELSIUS
            elif unit == "f":
                value = (value - 32) * Fraction(5, 9)
            celsius = value
    return celsius, pascal


def is_gas_volume_rate(text: str) -> bool:
    """Recognize a volume rate even when its reference conditions are unreadable."""
    return _FLOW_SPELLING.fullmatch(text.strip()) is not None


def parse_gas_volume_spelling(text: str) -> GasVolumeSpelling | None:
    """Read a volume rate and its absolute reference conditions, if recognized."""
    match = _FLOW_SPELLING.fullmatch(text.strip())
    if match is None:
        return None
    conditions = _reference_conditions((match["conditions"] or "").strip().casefold())
    if conditions is None:
        return None

    abbreviation = match["abbreviation"]
    per: _TimeBase
    if abbreviation is not None:
        abbreviation = abbreviation.casefold()
        per = "min" if abbreviation.endswith("m") else "h"
        liters = _LITERS_PER_VOLUME["cc" if abbreviation == "sccm" else "l"]
    else:
        per = "min" if match["time"].casefold().startswith("min") else "h"
        liters = _LITERS_PER_VOLUME[match["volume"].lower()]
    return GasVolumeSpelling(liters, per, *conditions)


def spelling_admits(spelling: GasVolumeSpelling, reference: GasReference) -> bool:
    """Check whether the rate and every stated condition agree with a reference unit."""
    return (
        spelling.liters_per_volume == 1
        and spelling.per == reference.per
        and spelling.celsius in (None, reference.celsius)
        and spelling.pascal in (None, reference.pascal)
    )


def is_setpoint_label(label: str) -> bool:
    """Identify a channel label marked as a setpoint."""
    return _SETPOINT_TOKEN.search(label) is not None


def excluded_quantity_kinds(label: str, source_header: str | None = None) -> frozenset[str]:
    """Return the measured flow kinds a setpoint label or value header cannot bind."""
    if is_setpoint_label(label) or (source_header is not None and is_setpoint_label(source_header)):
        return MEASURED_GAS_FLOW_KINDS
    return frozenset()
