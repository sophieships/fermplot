from fractions import Fraction

import pytest

from app.core.gas_references import (
    GAS_REFERENCES,
    is_setpoint_label,
    parse_gas_volume_spelling,
    spelling_admits,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nl/min", (1, "min", None, None)),
        ("nL/min 20°C 1 atm", (Fraction(1, 1_000_000_000), "min", 20, 101_325)),
        ("sL/hr@20°C", (1, "h", 20, None)),
        ("SL/h 20 °C, 1 atm", (1, "h", 20, 101_325)),
        ("slpm", (1, "min", None, None)),
        ("sccm", (Fraction(1, 1_000), "min", None, None)),
        ("Nm³/h", (1_000, "h", None, None)),
        ("L/min (20°C, 1.01325 bar)", (1, "min", 20, 101_325)),
        ("SL/min 20°C 1 barg", None),
        ("%", None),
        ("mol/h", None),
    ],
)
def test_parse_gas_volume_spelling(text, expected):
    spelling = parse_gas_volume_spelling(text)

    actual = (
        None
        if spelling is None
        else (spelling.liters_per_volume, spelling.per, spelling.celsius, spelling.pascal)
    )
    assert actual == expected


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Air Flow (setpoint)", True),
        ("Air Flow (LPM) SP", True),
        ("FAir2.SP [sL/h]", True),
        ("Air_Flow_SP", True),
        ("FAir2.PV [sL/h]", False),
        ("Air Flow (LPM)", False),
        ("Spargeflow", False),
    ],
)
def test_is_setpoint_label(label, expected):
    assert is_setpoint_label(label) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nl/min", True),
        ("nL/min 20°C 1 atm", False),
        ("SL/min @ 68°F, 1013.25 mbar", True),
        ("SL/min 293.15 K 101325 Pa", True),
        ("SL/min 20°C 100 kPa", False),
        ("SL/min 21.1°C 1 atm", False),
        ("sL/h", False),
        ("sccm", False),
    ],
)
def test_spelling_admits_only_matching_scale_time_base_and_stated_conditions(text, expected):
    reference = next(unit for unit in GAS_REFERENCES if unit.symbol == "SL/min 20°C 1 atm")
    spelling = parse_gas_volume_spelling(text)

    assert spelling is not None
    assert spelling_admits(spelling, reference) is expected
