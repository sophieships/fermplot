"""Propagate left-censored substrate readings through reactor balances."""

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import replace
from fractions import Fraction
from math import isfinite

from app.schemas.balance_specs import BalanceMethodName, BalanceParameters
from app.services.balance.evaluator.results import (
    BalanceOutcome,
    BalanceReason,
    BalanceReduction,
    CensoredAssay,
    CensoredBounds,
)
from app.services.balance.kernel import (
    ReactorRecord,
    Refusal,
    RefusalReason,
    Series,
    SpeciesBalance,
    species_yield_terms,
)
from app.services.scientific_methods import Outcome, ReasonCode

RecordReduction = Callable[[ReactorRecord], BalanceReduction | Refusal]


def _apply_censoring(
    record: ReactorRecord, species: str, assays: tuple[CensoredAssay, ...], reduce: RecordReduction
) -> BalanceReduction | Refusal:
    """Find the extrema of an affine balance quantity over independent assay limits."""
    base = reduce(record)
    if isinstance(base, Refusal) or base.value is None:
        return base
    concentration = record.concentrations_g_per_l[species]
    times, values = concentration.times_hours, concentration.values
    assert base.start_hours is not None and base.end_hours is not None
    left = max(0, bisect_right(times, base.start_hours) - 1)
    right = min(len(times) - 1, bisect_left(times, base.end_hours))
    candidates = sorted(
        (assay for assay in assays if times[left] <= assay.time_hours <= times[right]),
        key=lambda assay: assay.time_hours,
    )
    if not candidates:
        return base
    if not isfinite(base.value):
        return _nonfinite(base)
    changes = []
    for assay in candidates:
        index = bisect_left(times, assay.time_hours)
        variant = Series(
            times, (*values[:index], assay.reporting_limit_g_per_l, *values[index + 1 :])
        )
        endpoint = reduce(
            replace(
                record, concentrations_g_per_l={**record.concentrations_g_per_l, species: variant}
            )
        )
        if isinstance(endpoint, Refusal) or endpoint.value is None:
            return endpoint
        if not isfinite(endpoint.value):
            return _nonfinite(base)
        delta = endpoint.value - base.value
        # The rounded difference fixes the endpoints these methods already report. Two finite
        # endpoints can still differ by more than the number range.
        change = (
            Fraction(delta) if isfinite(delta) else Fraction(endpoint.value) - Fraction(base.value)
        )
        changes.append((assay, change))
    return _bounded(base, Fraction(base.value), changes)


def _bounded(
    base: BalanceReduction, value: Fraction, changes: Sequence[tuple[CensoredAssay, Fraction]]
) -> BalanceReduction:
    """Return the range the changes span, or the base where every assignment reports its value."""
    try:
        lower = float(value + sum(change for _, change in changes if change < 0))
        upper = float(value + sum(change for _, change in changes if change > 0))
    except OverflowError:
        return _nonfinite(base)
    if lower == upper:
        return base
    return replace(
        base,
        outcome=BalanceOutcome.BOUNDED,
        value=None,
        bounds=CensoredBounds(lower, upper, tuple(assay for assay, change in changes if change)),
        reason=BalanceReason.RESIDUAL_BELOW_QUANTIFICATION_LIMIT,
    )


def _nonfinite(base: BalanceReduction) -> BalanceReduction:
    return replace(
        base,
        outcome=Outcome.INCOMPATIBLE,
        value=None,
        reason=ReasonCode.NON_FINITE_VALUE,
        bounds=None,
    )


def _bounded_yield(
    record: ReactorRecord,
    start: float,
    end: float,
    parameters: BalanceParameters,
    assays: tuple[CensoredAssay, ...],
) -> BalanceReduction | Refusal:
    """Divide unchanged product formation by the range of positive consumption."""
    consumed = "consumed_concentration"

    def terms(given: ReactorRecord) -> tuple[SpeciesBalance, SpeciesBalance] | Refusal:
        return species_yield_terms(
            given,
            formed="formed_concentration",
            consumed=consumed,
            start_hours=start,
            end_hours=end,
            max_bracket_gap_hours=parameters.max_bracket_gap_hours,
        )

    balances = terms(record)
    if isinstance(balances, Refusal):
        return balances
    formed, substrate = balances
    product = formed.net_formation_g
    assert product is not None

    def consumption(given: ReactorRecord) -> BalanceReduction | Refusal:
        current = balances if given is record else terms(given)
        if isinstance(current, Refusal):
            return current
        amount = current[1].net_formation_g
        assert amount is not None
        return BalanceReduction(
            Outcome.VALUE,
            -amount,
            formed.start_hours,
            formed.end_hours,
            volume_correction=formed.volume_correction,
            volume_warning=formed.volume_warning or substrate.volume_warning,
            sample_share_warnings=formed.sample_share_warnings,
        )

    result = _apply_censoring(record, consumed, assays, consumption)
    if isinstance(result, Refusal):
        return result
    if result.bounds is None:
        if result.value is None:
            return result
        if result.value <= 0:
            return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=consumed)
        return replace(result, value=product / result.value)
    minimum, maximum = result.bounds.lower, result.bounds.upper
    assert minimum is not None and maximum is not None
    if maximum <= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=consumed)
    at_maximum = product / maximum
    at_minimum = product / minimum if minimum > 0 else None
    if not isfinite(at_maximum) or (at_minimum is not None and not isfinite(at_minimum)):
        return _nonfinite(result)
    if product < 0:
        lower, upper = at_minimum, at_maximum
    else:
        lower, upper = at_maximum, at_minimum if product > 0 else 0.0
    return replace(result, bounds=CensoredBounds(lower, upper, result.bounds.assays))


def reduce_bounded(
    record: ReactorRecord,
    method: BalanceMethodName,
    parameters: BalanceParameters,
    span: tuple[float, float],
    species: str,
    assays: tuple[CensoredAssay, ...],
    reduce: RecordReduction,
) -> BalanceReduction | Refusal:
    """Reduce a balance with censored inputs while keeping ordinary scalar refusals."""
    if method == "yield:v1":
        return _bounded_yield(record, *span, parameters, assays)
    return _apply_censoring(record, species, assays, reduce)
