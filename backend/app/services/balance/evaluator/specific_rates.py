"""Reduce the reactor's specific rate terms to scalar responses."""

import math

from app.schemas.balance_specs import BalanceParameters, SpecificRateParameters
from app.services.balance.evaluator.results import BalanceReduction
from app.services.balance.kernel.balance import MIN_GROWTH_OBSERVATIONS
from app.services.balance.kernel.record import ReactorRecord
from app.services.balance.kernel.refusals import Refusal, RefusalReason
from app.services.balance.kernel.specific_rates import specific_rate_terms
from app.services.scientific_methods import Outcome, RateFit, ReasonCode


def reduce_specific_rate(
    record: ReactorRecord,
    start: float,
    end: float,
    parameters: BalanceParameters,
    *,
    fitted: bool,
    require_positive_consumption: bool = True,
) -> BalanceReduction | Refusal:
    """Reduce the species ledger on integrated biomass to a mean or a fitted slope."""
    assert isinstance(parameters, SpecificRateParameters)
    species = "species"
    terms = specific_rate_terms(
        record,
        species,
        "biomass",
        start,
        end,
        max_bracket_gap_hours=parameters.max_bracket_gap_hours,
        minimum_fit_observations=MIN_GROWTH_OBSERVATIONS if fitted else None,
    )
    if isinstance(terms, Refusal):
        return terms
    direction = -1 if parameters.direction == "consumption" else 1
    check_consumption = direction < 0 and require_positive_consumption
    net = terms.formation.values
    times = terms.formation.times_hours
    if check_consumption and net[-1] >= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=species)
    reason = None
    outcome = Outcome.VALUE
    if fitted:
        fit = RateFit(logarithmic=False)
        for time, exposure, amount in zip(times, terms.exposure, net, strict=True):
            if time in terms.species_observations:
                fit.add(exposure, direction * amount)
        reduced = fit.finish()
        value, outcome, reason = reduced.value, reduced.outcome, reduced.reason
    else:
        value = direction * net[-1] / terms.exposure[-1]
    if check_consumption and value is not None and value <= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=species)
    if value is not None and not math.isfinite(value):
        return BalanceReduction(
            Outcome.INCOMPATIBLE, None, times[0], times[-1], ReasonCode.NON_FINITE_VALUE
        )
    return BalanceReduction(
        outcome,
        value,
        times[0],
        times[-1],
        reason,
        opening_amount=terms.opening,
        volume_correction=terms.closing_balance.volume_correction,
        volume_warning=terms.closing_balance.volume_warning,
        sample_share_warnings=terms.closing_balance.sample_share_warnings,
    )
