"""Measure family coverage and false calls for four equal normal means."""

from numpy.random import default_rng

from app.services.study_effects import Scale, StudyEffects, StudyUnit, fit_study_effects
from app.services.study_effects_contrasts import ComparisonPlan


def known_null_counts() -> dict[str, int]:
    """Count families with a false call in 2,000 independent draws."""
    rng = default_rng(333)
    units = [
        (level, f"{level}{index}")
        for level, size in zip("abcd", (2, 3, 4, 5), strict=True)
        for index in range(size)
    ]
    plans = {
        "dunnett_false_calls": ComparisonPlan(controls={"A": "b"}),
        "tukey_kramer_false_calls": ComparisonPlan(),
    }
    draws = 2000
    counts = dict.fromkeys(plans, 0)
    for _ in range(draws):
        sample = [
            StudyUnit(unit_id, None, {"A": level}, (float(value),), True)
            for (level, unit_id), value in zip(units, rng.standard_normal(len(units)), strict=True)
        ]
        for method, plan in plans.items():
            result = fit_study_effects(
                sample, ("A",), Scale.RAW, test_level=0.05, power=0.8, comparisons=plan
            )
            if not isinstance(result, StudyEffects):
                raise ValueError(f"The known-null fit refused: {result.reason.value}")
            counts[method] += any(effect.resolved for effect in result.effects)
    return {"draws": draws, **counts}
