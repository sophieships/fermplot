"""Input validation for the study effects model."""

import pytest

from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale
from tests.test_study_effects import _unit

ONE = [_unit("u", {"A": "a"}, 1.0)]
REPEATED_UNITS = [*ONE, _unit("u", {"A": "b"}, 2.0)]


@pytest.mark.parametrize(
    ("call", "reason"),
    [
        pytest.param(
            lambda: fit_study_effects(
                REPEATED_UNITS, ("A",), Scale.RAW, test_level=0.05, power=0.80
            ),
            "unit ids.*distinct",
            id="repeated unit",
        ),
        pytest.param(
            lambda: fit_study_effects(ONE, ("A", "B"), Scale.RAW, test_level=0.05, power=0.80),
            "level for each factor",
            id="missing level",
        ),
        pytest.param(
            lambda: fit_study_effects(ONE, (), Scale.RAW, test_level=0.05, power=0.80),
            "at least one name",
            id="no factor",
        ),
        pytest.param(
            lambda: fit_study_effects(ONE, ("A", "A"), Scale.RAW, test_level=0.05, power=0.80),
            "named once",
            id="repeated factor",
        ),
        pytest.param(lambda: _unit("u", {"A": "a"}, True), "response.*number", id="boolean"),
        pytest.param(lambda: _unit("u", {"A": "a"}, "1.0"), "response.*number", id="text"),
    ],
)
def test_a_malformed_call_raises(call, reason):
    with pytest.raises(ValueError, match=reason):
        call()
