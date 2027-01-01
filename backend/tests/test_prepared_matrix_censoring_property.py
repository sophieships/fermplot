"""Property coverage: a censored extremum is flagged exactly when censoring could change it.

A left-censored reading ``<L`` lies somewhere below ``L`` and a right-censored ``>R``
somewhere above ``R``. The oracle fills each censored reading with every admissible
exact value at, between or beyond the observed values and limits and reports whether any filling moves the
maximum or minimum of the observed values.

Set ``FERMPLOT_PROPERTY_MAX_EXAMPLES`` for an extended, randomized search.
"""

from __future__ import annotations

import os
from fractions import Fraction
from itertools import pairwise, product
from typing import Literal
from uuid import uuid4

from hypothesis import example, given, settings
from hypothesis import strategies as st

from app.schemas.prepared_study import PreparedCell, PreparedEvidence
from app.schemas.retained_inputs import (
    CalculationEvidence,
    RetainedAccounting,
    RetainedScalarResult,
    ScalarCensoringBounds,
)
from app.services.prepared_matrix_values import current_censoring
from app.services.scientific_methods import IMPLEMENTATION_DIGEST, Outcome, ReasonCode

_EXTENDED = os.environ.get("FERMPLOT_PROPERTY_MAX_EXAMPLES")
_settings = settings(
    max_examples=int(_EXTENDED or "300"), deadline=None, derandomize=_EXTENDED is None
)

_readings = st.one_of(
    st.sampled_from((0.0, 0.5, 1.0, 2.0, 5.0)), st.floats(min_value=0.0, max_value=100.0)
)


def _cell(
    method: Literal["max:v1", "min:v1"],
    observed: list[float],
    left: list[float],
    right: list[float],
):
    extremum = {"max:v1": max, "min:v1": min}[method]
    value = extremum(observed) if observed else None
    scalar = RetainedScalarResult(
        run_id=uuid4(),
        method=method,
        outcome=Outcome.MISSING if value is None else Outcome.VALUE,
        accounting=RetainedAccounting(
            quality_excluded=0,
            missing_value=0,
            untimed=0,
            outside_window=0,
            non_finite=0,
            included=len(observed),
        ),
        value=value,
        reason=ReasonCode.ACQUISITION_NONE_ELIGIBLE if value is None else None,
        origin_ids=(),
        evaluator_version=1,
        implementation_digest=IMPLEMENTATION_DIGEST,
    )
    bounds = ScalarCensoringBounds(
        left_count=len(left),
        largest_left_limit=max(left, default=None),
        right_count=len(right),
        smallest_right_limit=min(right, default=None),
    )
    evidence = PreparedEvidence.model_construct(
        resolver_exclusions={"result_censored": len(left) + len(right)},
        censoring_bounds=bounds,
    )
    return PreparedCell(
        response_id=uuid4(),
        analysis_result_id=uuid4(),
        freshness="current",
        scalar=scalar,
        evidence=evidence,
    )


def _could_change(method: str, observed, left, right) -> bool:
    extremum = {"max:v1": max, "min:v1": min}[method]
    values = [Fraction(value) for value in observed]
    current = extremum(values, default=None)
    anchors = sorted({*values, *map(Fraction, (*left, *right))})
    midpoints = {(low + high) / 2 for low, high in pairwise(anchors)}
    outside = {anchors[0] - 1, anchors[-1] + 1} if anchors else set()
    candidates = {*anchors, *midpoints, *outside}
    choices = [[c for c in candidates if c < limit] for limit in left]
    choices += [[c for c in candidates if c > limit] for limit in right]
    return any(
        extremum([*values, *filling], default=None) != current for filling in product(*choices)
    )


@given(
    method=st.sampled_from(("max:v1", "min:v1")),
    observed=st.lists(_readings, max_size=4),
    left=st.lists(_readings, max_size=3),
    right=st.lists(_readings, max_size=3),
)
@example(method="max:v1", observed=[2.0], left=[2.0], right=[])
@example(method="min:v1", observed=[2.0], left=[], right=[2.0])
@example(method="max:v1", observed=[], left=[1.0], right=[])
@_settings
def test_an_extremum_is_flagged_censored_exactly_when_a_filling_changes_it(
    method, observed, left, right
):
    assert current_censoring(_cell(method, observed, left, right)) == _could_change(
        method, observed, left, right
    )


def test_a_historical_final_value_cannot_prove_it_checked_a_later_limit():
    cell = _cell("max:v1", [7.4], [0.05], [])
    assert cell.scalar is not None
    old = cell.scalar.model_copy(update={"method": "last:v1", "evaluator_version": 6})
    assert current_censoring(cell.model_copy(update={"scalar": old}))


def test_calculated_extremum_does_not_compare_an_input_limit_to_the_output():
    cell = _cell("max:v1", [4.0], [3.0], [])
    assert isinstance(cell.scalar, RetainedScalarResult)
    calculation = CalculationEvidence(formula="Peak / substrate", left=[], right=[], omitted=0)
    scalar = cell.scalar.model_copy(update={"calculated": calculation})
    assert current_censoring(cell.model_copy(update={"scalar": scalar}))
