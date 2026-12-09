"""Property coverage for conversion along generated base-unit trees.

Units may be stored (an id and a symbol) or transient (no id, with or without a
symbol).

Set ``FERMPLOT_PROPERTY_MAX_EXAMPLES`` for an extended, randomized search.
"""

from __future__ import annotations

import math
import os
from fractions import Fraction
from uuid import uuid4

from hypothesis import given, settings
from hypothesis import strategies as st

from app.models.domain import Unit
from app.services.unit_conversion import conversion_coefficients, normalize_value
from tests.test_unit_conversion import _make_unit

_EXTENDED = os.environ.get("FERMPLOT_PROPERTY_MAX_EXAMPLES")
_settings = settings(
    max_examples=int(_EXTENDED or "300"), deadline=None, derandomize=_EXTENDED is None
)

_factors = st.one_of(
    st.sampled_from(
        (Fraction(1000), Fraction(1, 1000), Fraction(5, 9), Fraction(3600), Fraction(1, 60))
    ),
    st.fractions(min_value=Fraction(1, 10**4), max_value=Fraction(10**6), max_denominator=10**4),
)
_offsets = st.one_of(
    st.just(Fraction(0)),
    st.sampled_from((Fraction(27315, 100), Fraction(-160, 9))),
    st.fractions(min_value=-1000, max_value=1000, max_denominator=100),
)


@st.composite
def _trees(draw: st.DrawFn) -> list[Unit]:
    """A root and derived units, each derived from an earlier unit of the tree."""
    count = draw(st.integers(min_value=2, max_value=7))
    units: list[Unit] = []
    for index in range(count):
        kind = draw(st.sampled_from(("stored", "transient", "anonymous")))
        unit = Unit(
            id=uuid4() if kind == "stored" else None,
            symbol=None if kind == "anonymous" else f"u{index}",
            name=f"unit {index}",
            unit_type="test",
        )
        if units:
            base = draw(st.sampled_from(units))
            unit.base_unit_id = base.id
            unit.base_unit = base
            unit.set_conversion_factor(draw(_factors))
            unit.set_conversion_offset(draw(_offsets))
        units.append(unit)
    return units


@given(units=_trees(), data=st.data())
@_settings
def test_exact_coefficients_of_a_and_b_compose_to_the_identity(units, data):
    source = data.draw(st.sampled_from(units))
    target = data.draw(st.sampled_from(units))

    factor, offset = conversion_coefficients(source, target)
    back_factor, back_offset = conversion_coefficients(target, source)

    assert factor * back_factor == 1
    assert back_factor * offset + back_offset == 0


def _assert_round_trip(value: float, source: Unit, target: Unit) -> None:
    factor, _ = conversion_coefficients(source, target)

    converted = normalize_value(value, source, target)
    returned = normalize_value(converted, target, source)

    assert converted is not None and returned is not None
    if source is target:
        assert returned == value
    else:
        bound = (abs(1 / factor) * Fraction(math.ulp(converted)) + Fraction(math.ulp(returned))) / 2
        error = abs(Fraction(returned) - Fraction(value))
        assert error <= bound


@given(
    units=_trees(),
    data=st.data(),
    value=st.floats(min_value=-1e6, max_value=1e6),
)
@_settings
def test_a_value_converted_to_another_unit_and_back_is_unchanged_up_to_two_roundings(
    units, data, value
):
    source = data.draw(st.sampled_from(units))
    target = data.draw(st.sampled_from(units))
    _assert_round_trip(value, source, target)


def test_round_trip_bound_includes_subnormal_rounding():
    base = _make_unit("base")
    source = _make_unit("source", conversion_factor=Fraction(3, 4), base_unit=base)
    _assert_round_trip(2 * math.ulp(0.0), source, base)
