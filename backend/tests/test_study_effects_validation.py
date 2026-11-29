"""Input validation for the study effects model."""

import pytest

from app.services.study_effects import Scale, StudyUnit, fit_study_effects

UNIT = StudyUnit("u", "1", {"A": "a"}, (1.0,), True)
REPEATED_UNIT = StudyUnit("u", "1", {"A": "b"}, (2.0,), True)


@pytest.mark.parametrize(
    ("units", "factors", "reason"),
    [
        pytest.param([UNIT, REPEATED_UNIT], ("A",), "unit ids.*distinct", id="repeated unit"),
        pytest.param([UNIT], ("A", "B"), "level for each factor", id="missing level"),
        pytest.param([UNIT], (), "at least one name", id="no factor"),
        pytest.param([UNIT], ("A", "A"), "named once", id="repeated factor"),
    ],
)
def test_malformed_calls_to_fit_study_effects_raise(units, factors, reason):
    with pytest.raises(ValueError, match=reason):
        fit_study_effects(units, factors, Scale.RAW)


@pytest.mark.parametrize("response", [True, "1.0"], ids=["boolean", "text"])
def test_study_units_reject_non_numeric_responses(response):
    with pytest.raises(ValueError, match="response.*number"):
        StudyUnit("u", "1", {"A": "a"}, (response,), True)
