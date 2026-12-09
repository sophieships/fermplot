"""Fit each campaign and count, per reported effect, how often its interval holds each truth.

Fits are kept as plain data on the analysis scale: on the log scale an effect's estimate,
bounds and detectable effect are the logarithms of the reported ratios, so an
interval holds a truth exactly when its back-transformed interval holds the truth's ratio.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.schemas.study_effects_screening import EffectsScreeningFit
from app.services.study_effects import Scale, StudyEffects, fit_study_effects
from app.services.study_effects_contrasts import ComparisonPlan
from app.services.study_effects_matrix import Refusal
from scripts.study_calibration.design import (
    CONTROL_LEVELS,
    FACTORS,
    NUMERIC_FACTORS,
    RESPONSES,
    UNUSED_FACTOR,
    DesignUnit,
    Variant,
    study_units,
)
from scripts.study_calibration.estimands import TRUTHS, EffectKey, Truth

MODELS: Mapping[Variant, Mapping[str, tuple[str, ...]]] = {
    Variant.PLANTED: {"pilot": FACTORS},
    Variant.NULL: {"pilot": FACTORS, "with_unused_factor": (*FACTORS, UNUSED_FACTOR)},
}
SCALES = (Scale.RAW, Scale.LOG)
CALIBRATION_TEST_LEVEL = 0.05
Summary = dict[str, Any]


def summarize(result: StudyEffects | EffectsScreeningFit | Refusal) -> Summary:
    """One fit as plain data on the analysis scale, or its refusal reason."""
    if isinstance(result, Refusal):
        return {"refusal": result.reason.value}
    if isinstance(result, EffectsScreeningFit):
        raise ValueError("Interval calibration requires residual degrees of freedom.")
    analysis = math.log if result.scale is Scale.LOG else float
    effects = []
    for effect in result.effects:
        if effect.detectable_effect is None:
            raise ValueError(
                f"Interval calibration requires detectable_effect for {effect.factor!r}"
            )
        effects.append(
            [
                effect.factor,
                effect.level,
                effect.reference,
                analysis(effect.estimate),
                analysis(effect.low),
                analysis(effect.high),
                analysis(effect.detectable_effect),
                effect.resolved,
                effect.standard_error,
                effect.adjustment,
            ]
        )
    return {
        "df": result.residual_df,
        "left_out": len(result.left_out),
        "effects": effects,
        "terms": [[list(term.factors), term.p_value, term.resolved] for term in result.terms],
    }


def fit_campaign(
    variant: Variant,
    units: Sequence[DesignUnit],
    values: Mapping[str, Mapping[str, float | None]],
) -> dict[str, dict[str, dict[str, Summary]]]:
    """Every model of the variant on every response and scale, by model, response, scale."""
    fits: dict[str, dict[str, dict[str, Summary]]] = {}
    for model, factors in MODELS[variant].items():
        for response in RESPONSES:
            observed = {unit.label: values[unit.label][response.key] for unit in units}
            fits.setdefault(model, {})[response.key] = {
                scale.value: summarize(
                    fit_study_effects(
                        study_units(units, factors, observed),
                        factors,
                        scale,
                        test_level=CALIBRATION_TEST_LEVEL,
                        power=0.80,
                        declared_numeric=NUMERIC_FACTORS,
                        comparisons=ComparisonPlan(controls=CONTROL_LEVELS),
                    )
                )
                for scale in SCALES
            }
    return fits


def is_null(variant: Variant, factors: Sequence[str]) -> bool:
    """Whether a term is null by construction: the null variant's block, the unused factor."""
    return variant is Variant.NULL and (not factors or UNUSED_FACTOR in factors)


@dataclass
class _EffectCount:
    adjustment: str
    fits: int = 0
    estimate: float = 0.0
    half_width: float = 0.0
    standard_error: float = 0.0
    resolved: int = 0
    covered: Counter[str] = field(default_factory=Counter)
    powered: int = 0
    powered_resolved: int = 0


def _mean(total: float, count: int) -> float | None:
    return total / count if count else None


def tally(
    variant: Variant,
    summaries: Sequence[Summary],
    truths: Mapping[str, Mapping[EffectKey, Truth | None]],
) -> dict[str, Any]:
    """Count fits, refusals, covered intervals, resolutions and power over campaigns.

    An interval holds a truth when the truth is within it, bounds included. The power
    count takes the fits whose detectable effect is at most the size of the
    ``expected_estimate`` truth and counts how many of them resolve the effect.
    """
    refusals: Counter[str] = Counter()
    effects: dict[EffectKey, _EffectCount] = {}
    terms: dict[tuple[str, ...], list[int]] = {}
    families: dict[tuple[str | None, str], Counter[str]] = {}
    fits = incomplete = 0
    for summary in summaries:
        if "refusal" in summary:
            refusals[summary["refusal"]] += 1
            continue
        fits += 1
        incomplete += summary["left_out"] > 0
        family_coverage: dict[tuple[str | None, str], list[bool | None]] = {}
        family_false_calls: set[tuple[str | None, str]] = set()
        for row in summary["effects"]:
            factor, level, reference, estimate, low, high, smallest, resolved, se, adjustment = row
            key = (factor, level, reference)
            family = (factor, adjustment)
            count = effects.setdefault(key, _EffectCount(adjustment))
            half_width = (high - low) / 2
            count.fits += 1
            count.estimate += estimate
            count.half_width += half_width
            count.standard_error += se
            count.resolved += resolved
            for name in TRUTHS:
                truth = truths[name].get(key)
                if truth is not None and low <= truth.value <= high:
                    count.covered[name] += 1
            expected = truths["expected_estimate"].get(key)
            family_coverage.setdefault(family, []).append(
                None if expected is None else low <= expected.value <= high
            )
            if resolved and is_null(variant, () if factor is None else (factor,)):
                family_false_calls.add(family)
            if expected is not None and abs(expected.value) >= smallest:
                count.powered += 1
                count.powered_resolved += resolved
        for family, covered in family_coverage.items():
            row = families.setdefault(family, Counter())
            row["fits"] += 1
            row["truth_available"] += None not in covered
            row["covered"] += all(covered)
            row["false_calls"] += family in family_false_calls
        for factors, _, resolved in summary["terms"]:
            row = terms.setdefault(tuple(factors), [0, 0])
            row[0] += 1
            row[1] += resolved
    return {
        "fits": fits,
        "fits_with_units_left_out": incomplete,
        "refusals": dict(sorted(refusals.items())),
        "effects": [_effect_row(variant, key, count, truths) for key, count in effects.items()],
        "families": [
            {"factor": factor, "adjustment": adjustment, **counts}
            for (factor, adjustment), counts in families.items()
        ],
        "terms": [
            {
                "factors": list(factors),
                "null": is_null(variant, factors),
                "fits": row[0],
                "resolved": row[1],
            }
            for factors, row in terms.items()
        ],
    }


def _effect_row(
    variant: Variant,
    key: EffectKey,
    count: _EffectCount,
    truths: Mapping[str, Mapping[EffectKey, Truth | None]],
) -> dict[str, Any]:
    factor, level, reference = key
    truth_rows: dict[str, Any] = {}
    for name in TRUTHS:
        truth = truths[name].get(key)
        truth_rows[name] = (
            None
            if truth is None
            else {
                "value": truth.value,
                "mc_se": truth.mc_se,
                "covered": count.covered[name],
            }
        )
    return {
        "factor": factor,
        "level": level,
        "reference": reference,
        "adjustment": count.adjustment,
        "null": is_null(variant, () if factor is None else (factor,)),
        "fits": count.fits,
        "mean_estimate": _mean(count.estimate, count.fits),
        "mean_half_width": _mean(count.half_width, count.fits),
        "mean_standard_error": _mean(count.standard_error, count.fits),
        "resolved": count.resolved,
        "truth": truth_rows,
        "power": {
            "fits_at_or_above_detectable_effect": count.powered,
            "resolved": count.powered_resolved,
        },
    }
