"""Measure comparison calls for normal groups with tied and planted means."""

from collections.abc import Sequence

from numpy.random import default_rng

from app.core.response_objective import ResponseObjective
from app.services.study_effects import Scale, StudyEffects, StudyUnit, fit_study_effects
from app.services.study_effects_contrasts import ComparisonPlan
from app.services.study_effects_matrix import Refusal


def _fit(sample: Sequence[StudyUnit], plan: ComparisonPlan) -> StudyEffects:
    result = fit_study_effects(
        sample, ("A",), Scale.RAW, test_level=0.05, power=0.8, comparisons=plan
    )
    if isinstance(result, Refusal):
        raise ValueError(f"The calibration fit refused: {result.reason.value}")
    if not isinstance(result, StudyEffects):
        raise ValueError("Comparison calibration requires residual degrees of freedom.")
    return result


def known_null_counts() -> dict[str, int | dict[str, int | float]]:
    """Count null pairwise calls and Hsu calls over 2,000 independent draws per case."""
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
    hsu_plan = ComparisonPlan(objective=ResponseObjective.MAXIMIZE)
    scenarios = {
        "hsu_planted": ("d", 1.0),
        "hsu_planted_smallest": ("a", 1.0),
        "hsu_near_tie": ("d", 0.05),
    }
    exact_tie = (None, 0.0)
    draws = 2000
    pairwise_counts = dict.fromkeys(plans, 0)
    errors = ("true_best_called_not_best", "other_called_best", "family_false_calls")
    hsu_counts = {case: dict.fromkeys(errors, 0) for case in scenarios}
    tied_not_best = 0
    for _ in range(draws):
        noise = rng.standard_normal(len(units))
        samples = {
            (best, margin): [
                StudyUnit(
                    unit_id,
                    None,
                    {"A": level},
                    (float(value) + (margin if level == best else 0),),
                    True,
                )
                for (level, unit_id), value in zip(units, noise, strict=True)
            ]
            for best, margin in (exact_tie, *scenarios.values())
        }
        for method, plan in plans.items():
            pairwise_counts[method] += any(
                e.resolved for e in _fit(samples[exact_tie], plan).effects
            )
        tied_not_best += any(
            e.best_call == "not_best" for e in _fit(samples[exact_tie], hsu_plan).effects
        )
        for case, (best, margin) in scenarios.items():
            effects = _fit(samples[best, margin], hsu_plan).effects
            best_excluded = any(e.level == best and e.best_call == "not_best" for e in effects)
            other_selected = any(e.level != best and e.best_call == "best" for e in effects)
            hsu_counts[case]["true_best_called_not_best"] += best_excluded
            hsu_counts[case]["other_called_best"] += other_selected
            hsu_counts[case]["family_false_calls"] += best_excluded or other_selected
    return {
        "draws": draws,
        **pairwise_counts,
        "hsu_exact_tie_not_best": tied_not_best,
        **{case: {"margin": margin, **hsu_counts[case]} for case, (_, margin) in scenarios.items()},
    }
