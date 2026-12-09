"""Property coverage for the spread of repeated balance assay readings.

Blank-corrected readings can be negative, and the spread of a set of readings does not
depend on their sign: negating every reading negates every pooled value and leaves each
disagreement and its relative spread unchanged.

Set ``FERMPLOT_PROPERTY_MAX_EXAMPLES`` for an extended, randomized search.
"""

from __future__ import annotations

import os
from uuid import UUID

from hypothesis import given, settings
from hypothesis import strategies as st

from app.services.balance.evaluator import BalanceObservation, reduce_assay_repeats
from tests.test_balance_repeats import _reading

_EXTENDED = os.environ.get("FERMPLOT_PROPERTY_MAX_EXAMPLES")
_settings = settings(
    max_examples=int(_EXTENDED or "300"), deadline=None, derandomize=_EXTENDED is None
)

_concentrations = st.one_of(
    st.floats(min_value=-5.0, max_value=200.0),
    st.sampled_from((0.0, 1.0, -1.0, 2.5)),
)


@st.composite
def _readings(draw: st.DrawFn) -> list[tuple[float, float, BalanceObservation]]:
    readings = []
    times = draw(st.lists(st.sampled_from((0.0, 4.0, 10.5, 24.0)), min_size=1, unique=True))
    for time in times:
        for sample in range(draw(st.integers(min_value=1, max_value=3))):
            for aliquot in draw(st.sampled_from(((None,), ("A",), ("A", "B")))):
                for injection in draw(st.sampled_from(((None,), ("1",), ("1", "2", "3")))):
                    value = draw(_concentrations)
                    reading = BalanceObservation(
                        value=value,
                        time_hours=time,
                        origin_id=f"{time}-{sample}-{aliquot}-{injection}",
                        acquisition_id=UUID(int=1),
                        quality="good",
                        sample_id=UUID(int=sample + 1),
                        sample_code=f"S{sample}",
                        aliquot=aliquot,
                        injection=injection,
                    )
                    readings.append((time, value, reading))
    return readings


def _disagreements(reduction):
    return [
        (
            item.time_hours,
            item.level,
            tuple(reading.origin_id for reading in item.readings),
            item.relative_spread,
        )
        for item in reduction.disagreements
    ]


@given(
    admitted=_readings(),
    limit=st.one_of(st.none(), st.floats(min_value=0.0, max_value=0.5)),
)
@_settings
def test_repeat_spread_is_non_negative_and_ignores_the_sign_of_the_readings(admitted, limit):
    mixed_sign_time = 1.0
    admitted = [
        *admitted,
        (mixed_sign_time, -1.0, _reading(-1.0, time=mixed_sign_time)),
        (mixed_sign_time, 3.0, _reading(3.0, "2", time=mixed_sign_time)),
    ]
    negated = [(time, -value, reading) for time, value, reading in admitted]

    reduction = reduce_assay_repeats(admitted, limit=limit)
    mirrored = reduce_assay_repeats(negated, limit=limit)

    assert [
        (item.level, item.relative_spread)
        for item in reduction.disagreements
        if item.time_hours == mixed_sign_time
    ] == [("injections", 4)]
    assert all(
        item.relative_spread is None or item.relative_spread >= 0
        for item in reduction.disagreements
    )
    assert _disagreements(mirrored) == _disagreements(reduction)
    assert mirrored.points == [(time, -value) for time, value in reduction.points]
