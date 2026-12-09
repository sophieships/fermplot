"""Evaluate balance quantities of an open reactor from one resolved input per role.

The arithmetic is ``reactor_balance``'s and the growth fit is ``rate:v1``'s. The evaluator
reduces admitted observations and turns balance refusals into no-result reasons of the same name
(``docs/contracts/scientific-specifications.md``, "Balance quantities on several inputs").
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from uuid import UUID

from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import (
    CONCENTRATION_ROLES,
    OPTICAL_DENSITY_ROLES,
    SPECIES_ROLES,
    BalanceParameters,
    BalanceRole,
    ScientificSpecV2,
    SpecificRateCalculation,
)
from app.schemas.scientific_specs import BalanceMethod
from app.services.balance.evaluator import admission as scientific_balance_admission
from app.services.balance.evaluator.bounds import reduce_bounded
from app.services.balance.evaluator.results import (
    BalanceReduction,
    BalanceResult,
    IntervalCovers,
    IntervalWithheld,
    account_for_record,
    refused,
)
from app.services.balance.evaluator.specific_rates import reduce_specific_rate
from app.services.balance.kernel.balance import (
    corrected_log_amounts,
    species_balance,
    species_yield,
)
from app.services.balance.kernel.gas_record import GasTotals
from app.services.balance.kernel.record import ReactorRecord, Series
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.run_facts.facts import RunFacts, apply_run_facts
from app.services.scientific_methods import Outcome, RateFit, RunEvaluationInput, version_digest

__all__ = [
    "BALANCE_METHODS",
    "BalanceMethodDefinition",
    "evaluate_balance",
    "method_implementation_digest",
]


def _net_formation(
    record: ReactorRecord, start: float, end: float, parameters: BalanceParameters
) -> BalanceReduction | Refusal:
    (species,) = record.concentrations_g_per_l
    balance = species_balance(
        record, species, start, end, max_bracket_gap_hours=parameters.max_bracket_gap_hours
    )
    if isinstance(balance, Refusal):
        return balance
    return BalanceReduction(
        Outcome.VALUE,
        balance.net_formation_g,
        balance.start_hours,
        balance.end_hours,
        opening_amount=balance.opening_amount,
        volume_correction=balance.volume_correction,
        volume_warning=balance.volume_warning,
        sample_share_warnings=balance.sample_share_warnings,
    )


def _yield(
    record: ReactorRecord, start: float, end: float, parameters: BalanceParameters
) -> BalanceReduction | Refusal:
    result = species_yield(
        record,
        formed="formed_concentration",
        consumed="consumed_concentration",
        start_hours=start,
        end_hours=end,
        max_bracket_gap_hours=parameters.max_bracket_gap_hours,
    )
    if isinstance(result, Refusal):
        return result
    span = result.formed
    return BalanceReduction(
        Outcome.VALUE,
        result.value_g_per_g,
        span.start_hours,
        span.end_hours,
        volume_correction=span.volume_correction,
        volume_warning=span.volume_warning or result.consumed.volume_warning,
        sample_share_warnings=span.sample_share_warnings,
    )


def _growth(
    record: ReactorRecord, start: float, end: float, parameters: BalanceParameters
) -> BalanceReduction | Refusal:
    corrected = corrected_log_amounts(
        record, "concentration", start, end, max_bracket_gap_hours=parameters.max_bracket_gap_hours
    )
    if isinstance(corrected, Refusal):
        return corrected
    fit = RateFit(logarithmic=False)
    for time, value in zip(corrected.times_hours, corrected.values, strict=True):
        fit.add(time, value)
    reduced = fit.finish()
    return BalanceReduction(
        reduced.outcome, reduced.value, fit.start, fit.end, reduced.reason, reduced.fit
    )


@dataclass(frozen=True, slots=True)
class BalanceMethodDefinition:
    """A balance method's version, its reduction and what its uncertainty covers.

    ``logged_role`` is the input whose observations that are not positive are left out of
    a log and counted as ``nonpositive``.
    """

    version: int
    reduce: (
        Callable[[ReactorRecord, float, float, BalanceParameters], BalanceReduction | Refusal]
        | None
    ) = None
    logged_role: BalanceRole | None = None
    interval_covers: IntervalCovers | None = None
    interval_withheld: IntervalWithheld | None = None


BALANCE_METHODS: Mapping[BalanceMethod, BalanceMethodDefinition] = {
    "net_formation:v1": BalanceMethodDefinition(
        1, _net_formation, interval_withheld="not_propagated_through_balance"
    ),
    "yield:v1": BalanceMethodDefinition(
        1, _yield, interval_withheld="not_propagated_through_balance"
    ),
    "growth_rate_on_amounts:v1": BalanceMethodDefinition(
        1, _growth, logged_role="concentration", interval_covers="scatter_about_fit"
    ),
    "specific_rate:v1": BalanceMethodDefinition(
        1,
        partial(reduce_specific_rate, fitted=True),
        interval_withheld="not_propagated_through_balance",
    ),
    "mean_specific_rate:v1": BalanceMethodDefinition(
        1,
        partial(reduce_specific_rate, fitted=False),
        interval_withheld="not_propagated_through_balance",
    ),
    "closure:v1": BalanceMethodDefinition(2, interval_withheld="not_propagated_through_balance"),
    "mass_closure:v1": BalanceMethodDefinition(
        3, interval_withheld="not_propagated_through_balance"
    ),
}


def method_implementation_digest(method: BalanceMethod) -> str:
    """Return the implementation identity of one balance method's version."""
    return version_digest(method, BALANCE_METHODS[method].version)


def _record(
    series: Mapping[str, Series],
    names: Mapping[str, str],
) -> ReactorRecord:
    return ReactorRecord(
        volume=None,
        concentrations_g_per_l={
            names.get(role, role): series[role] for role in series if role in CONCENTRATION_ROLES
        },
        sampled_volume_l=series.get("sampled_volume"),
        delivered_g={
            names.get(role, role): series[delivered]
            for role, delivered in SPECIES_ROLES.items()
            if role in series and delivered in series
        },
    )


def _refusal_role(refusal: Refusal, result: BalanceResult) -> str | None:
    if refusal.reason is RefusalReason.NO_VOLUME_CHANNEL or refusal.channel is Channel.VOLUME:
        return "volume"
    if refusal.channel is Channel.SAMPLED_VOLUME:
        return "sampled_volume"
    if result.method == "net_formation:v1" and refusal.species is not None:
        return "delivered" if refusal.channel is Channel.DELIVERED else "concentration"
    species = next((role for role in CONCENTRATION_ROLES if role == refusal.species), None)
    if species is not None and refusal.channel is Channel.DELIVERED:
        return SPECIES_ROLES.get(species)
    if species == "formed_concentration" and "formed_optical_density" in result.calibrations:
        return "formed_optical_density"
    return species


def evaluate_balance(
    spec: ScientificSpecV2,
    inputs: Mapping[BalanceRole, RunEvaluationInput],
    identities: Mapping[UUID, MetricIdentity],
    *,
    facts: RunFacts,
    channels: Mapping[UUID, Series],
    gas_totals: GasTotals | None = None,
) -> BalanceResult:
    """Evaluate one run's balance quantity from one resolved input per role.

    The inputs must already be on one clock: the balance places online readings at
    observation times, and nothing here checks a source or an origin. Each input's values
    are in its role's basis (g/L, g or L), which the caller converted to. Optical density
    values are in the metric's canonical unit. Every input's
    observations land in the evaluator's buckets in their order; an online reading outside
    the readings that bracket the window is ``outside_window``. A balance refusal is a
    no-result reason of the same name, with the role and the time or segment that decided it.
    The run facts and their channels supply the working volume, withdrawals, solution
    deliveries, opening context and calibrations. The metric identities name the species.
    An element closure is ``scientific_closure.evaluate_closure``'s and a mass closure
    ``scientific_mass.evaluate_mass_closure``'s.

    Raises:
        ValueError: the spec is a closure or a mass closure, or the inputs contradict the
            spec or each other: roles other than the spec's, inputs of different runs or
            phase instances, dimensionless values, an observation from another
            acquisition, or a reason in the wrong slot.
    """
    method = spec.calculation.method
    if method == "closure:v1":
        raise ValueError("a closure is evaluated by evaluate_closure")
    if method == "mass_closure:v1":
        raise ValueError("a mass closure is evaluated by evaluate_mass_closure")
    definition = BALANCE_METHODS[method]
    reducer = definition.reduce
    assert reducer is not None
    keyed: dict[str, RunEvaluationInput] = {role: given for role, given in inputs.items()}
    empty = BalanceResult(
        run_id=scientific_balance_admission.one_run(spec, keyed),
        method=method,
        outcome=Outcome.MISSING,
        accounting={},
        interval_covers=definition.interval_covers,
        interval_withheld=definition.interval_withheld,
        operation_mode=facts.operation_mode,
    )
    facts.check_run(empty.run_id)
    role_species = {
        role: code
        for role, given in spec.inputs.items()
        if role in CONCENTRATION_ROLES | OPTICAL_DENSITY_ROLES.keys()
        and (code := identities[given.metric_id].species) is not None
    }
    if "formed_optical_density" in role_species:
        role_species.setdefault("formed_concentration", role_species["formed_optical_density"])
    opening = facts.opening
    opening_role = None
    censored_role = None
    names = {}
    if method == "net_formation:v1":
        formation_species = role_species.get("concentration")
        if formation_species is None or formation_species == "":
            raise ValueError("net formation requires the concentration metric's species code")
        opening_role = "concentration"
        names[opening_role] = formation_species
        if formation_species in opening.substrates:
            censored_role = opening_role
    elif isinstance(spec.calculation, SpecificRateCalculation):
        opening_role = "species"
        if spec.calculation.parameters.direction == "consumption":
            censored_role = opening_role
    elif method == "yield:v1":
        censored_role = "consumed_concentration"
    admitted = scientific_balance_admission.admit_inputs(
        empty,
        spec,
        keyed,
        offline=CONCENTRATION_ROLES | OPTICAL_DENSITY_ROLES.keys(),
        calibrations=facts.calibrations,
        logged=definition.logged_role,
        opening_hours=opening.inoculation_hours if method == "net_formation:v1" else None,
        censored_role=censored_role,
    )
    if isinstance(admitted, BalanceResult):
        return admitted
    assay_origins = None
    if opening_role is not None and opening_role in admitted.assay_origins:
        assay_origins = {
            names.get(opening_role, opening_role): admitted.assay_origins[opening_role]
        }
    parameters = spec.calculation.parameters
    record = apply_run_facts(
        _record(admitted.series, names),
        facts,
        channels,
        max_bracket_gap_hours=parameters.max_bracket_gap_hours,
        assay_origins=assay_origins,
        species_by_role={
            names.get(role, role): code
            for role, code in role_species.items()
            if role in CONCENTRATION_ROLES
        },
        delivery_roles={names.get(role, role): given for role, given in SPECIES_ROLES.items()},
        gas_totals=gas_totals,
    )
    if isinstance(record, Refusal):
        return refused(admitted.result, record, _refusal_role(record, admitted.result))
    result = account_for_record(admitted.result, record)

    def reduce(given: ReactorRecord) -> BalanceReduction | Refusal:
        return reducer(given, *admitted.bounds, parameters)

    if admitted.censored_assays and censored_role is not None:
        reduced = reduce_bounded(
            record,
            method,
            parameters,
            admitted.bounds,
            names.get(censored_role, censored_role),
            admitted.censored_assays,
            reduce,
        )
    else:
        reduced = reduce(record)
    if isinstance(reduced, Refusal):
        return refused(result, reduced, _refusal_role(reduced, result))
    return replace(
        result,
        outcome=reduced.outcome,
        value=reduced.value,
        reason=reduced.reason,
        actual_start_hours=reduced.start_hours,
        actual_end_hours=reduced.end_hours,
        fit=reduced.fit,
        opening_amount=reduced.opening_amount,
        volume_correction=reduced.volume_correction,
        volume_warning=reduced.volume_warning,
        sample_share_warnings=reduced.sample_share_warnings,
        bounds=reduced.bounds,
        display_value=reduced.bounds.display_value if reduced.bounds is not None else None,
    )
