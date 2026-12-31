"""Evaluate balance quantities of an open reactor from one resolved input per role.

The arithmetic comes from the balance kernel and the growth fit from ``rate:v1``. The evaluator
reduces admitted observations and turns balance refusals into no-result reasons of the same name
(``docs/contracts/scientific-specifications.md``, "Balance quantities on several inputs").
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from fractions import Fraction
from typing import cast

from app.db.seeds.cell_units import CELLS_PER_LITER, MILLION_CELLS_PER_MILLILITER
from app.schemas.balance_roles import CellSpecificUnit, cell_biomass_role, cell_rate_unit
from app.schemas.balance_specs import (
    CONCENTRATION_ROLES,
    OPTICAL_DENSITY_ROLES,
    SPECIES_ROLES,
    BalanceCalculation,
    BalanceParameters,
    ProductivityCalculation,
    SpecificRateCalculation,
)
from app.services.balance.evaluator.admission import admit_inputs
from app.services.balance.evaluator.bounds import reduce_bounded
from app.services.balance.evaluator.evaluation import BalanceEvaluation, BalanceMethodDefinition
from app.services.balance.evaluator.productivity import productivity_refusal, reduce_productivity
from app.services.balance.evaluator.results import (
    BalanceReduction,
    BalanceResult,
    refused,
)
from app.services.balance.evaluator.specific_rates import reduce_specific_rate
from app.services.balance.kernel import (
    Channel,
    ReactorRecord,
    Refusal,
    RefusalReason,
    Series,
    corrected_log_amounts,
    species_balance,
    species_yield,
)
from app.services.balance.run_facts import apply_run_facts
from app.services.scientific_methods import Outcome, RateFit, ResolvedEventInstant
from app.services.unit_conversion import (
    ConversionOverflowError,
    conversion_coefficients,
    normalize_value,
)

_CELL_DENSITY_SCALE, _ = conversion_coefficients(MILLION_CELLS_PER_MILLILITER, CELLS_PER_LITER)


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


def _record(
    series: Mapping[str, Series],
    names: Mapping[str, str],
    count_role: str | None,
    unit: CellSpecificUnit | None,
) -> ReactorRecord:
    densities: dict[str, Series] = {}
    if unit is not None:
        assert count_role is not None
        densities[count_role] = series[count_role]
    elif count_role is not None:
        density = series[count_role]
        densities[count_role] = Series(
            density.times_hours,
            [
                cast(float, normalize_value(value, MILLION_CELLS_PER_MILLILITER, CELLS_PER_LITER))
                for value in density.values
            ],
        )
    return ReactorRecord(
        volume=None,
        concentrations_g_per_l={
            names.get(role, role): series[role]
            for role in series
            if role in CONCENTRATION_ROLES and role != count_role
        },
        sampled_volume_l=series.get("sampled_volume"),
        delivered_g={
            names.get(role, role): series[delivered]
            for role, delivered in SPECIES_ROLES.items()
            if role in series and delivered in series
        },
        cell_densities=densities,
        cell_density_scale=_CELL_DENSITY_SCALE if unit is not None else Fraction(1),
    )


def _refusal_role(refusal: Refusal, result: BalanceResult) -> str | None:
    if refusal.reason is RefusalReason.NO_VOLUME_CHANNEL or refusal.channel is Channel.VOLUME:
        return "volume"
    if refusal.channel is Channel.SAMPLED_VOLUME:
        return "sampled_volume"
    if refusal.reason is RefusalReason.FINAL_HARVEST_WITHDRAWAL_MISSING:
        return "final_harvest"
    if (
        result.method in {"net_formation:v1", "volumetric_productivity:v1"}
        and refusal.species is not None
    ):
        return "delivered" if refusal.channel is Channel.DELIVERED else "concentration"
    species = next((role for role in CONCENTRATION_ROLES if role == refusal.species), None)
    if species is not None and refusal.channel is Channel.DELIVERED:
        return SPECIES_ROLES.get(species)
    if species == "formed_concentration" and "formed_optical_density" in result.calibrations:
        return "formed_optical_density"
    return species


def evaluate_amount(
    evaluation: BalanceEvaluation, definition: BalanceMethodDefinition
) -> BalanceResult:
    """Evaluate formation, yield, growth, or a specific rate from the reactor record."""
    spec, facts = evaluation.spec, evaluation.facts
    calculation = spec.calculation
    assert isinstance(
        calculation, (BalanceCalculation, ProductivityCalculation, SpecificRateCalculation)
    )
    productivity = isinstance(calculation, ProductivityCalculation)
    unit = cell_rate_unit(spec, evaluation.identities, evaluation.species)
    empty = replace(
        evaluation.empty_result(definition),
        unit="g/(L·h)"
        if productivity
        else ("cells·day" if calculation.method == "viable_cell_integrals:v1" else unit),
    )
    facts.check_run(empty.run_id)
    if productivity and (failure := productivity_refusal(empty, facts, evaluation.harvest)):
        return failure
    closing = (
        evaluation.harvest.time_hours
        if isinstance(evaluation.harvest, ResolvedEventInstant)
        else None
    )
    role_species: dict[str, str] = {
        role: code
        for role, given in spec.inputs.items()
        if role in CONCENTRATION_ROLES | OPTICAL_DENSITY_ROLES.keys()
        and (code := evaluation.identities[given.metric_id].species) is not None
    }
    if "formed_optical_density" in role_species:
        role_species.setdefault("formed_concentration", role_species["formed_optical_density"])
    count_role = cell_biomass_role(spec)
    if count_role is not None:
        identity = evaluation.identities[spec.inputs[count_role].metric_id]
        if not identity.cell_density:
            count_role = None
        elif identity.species != "viable_cells":
            return refused(empty, Refusal("balance_role_invalid"), count_role)
    if count_role is None and calculation.method == "viable_cell_integrals:v1":
        return refused(empty, Refusal("balance_role_invalid"), "biomass")
    opening = facts.opening
    opening_role = definition.opening_role
    names: dict[str, str] = {}
    if definition.species_keyed:
        assert opening_role is not None
        formation_species = role_species.get(opening_role)
        if formation_species is None or formation_species == "":
            raise ValueError("net formation requires the concentration metric's species code")
        names[opening_role] = formation_species
    censored_role = (
        definition.censored_role(spec, opening, role_species)
        if definition.censored_role is not None
        else None
    )
    admitted = admit_inputs(
        empty,
        spec,
        evaluation.inputs,
        offline=CONCENTRATION_ROLES | OPTICAL_DENSITY_ROLES.keys(),
        calibrations=facts.calibrations,
        logged=definition.logged_role,
        opening_hours=opening.inoculation_hours if definition.opens_at_inoculation else None,
        closing_hours=closing if productivity else None,
        final_harvest_hours=facts.withdrawals_for(None).final_harvest_hours
        if calculation.method != "viable_cell_integrals:v1" and not productivity
        else None,
        censored_role=censored_role,
    )
    if isinstance(admitted, BalanceResult):
        return admitted
    assay_origins = None
    if opening_role is not None and opening_role in admitted.assay_origins:
        assay_origins = {
            names.get(opening_role, opening_role): admitted.assay_origins[opening_role]
        }
    parameters = calculation.parameters
    try:
        base_record = _record(admitted.series, names, count_role, unit)
    except ConversionOverflowError:
        return refused(admitted.result, Refusal(RefusalReason.OUT_OF_RANGE), count_role)
    record = apply_run_facts(
        base_record,
        facts,
        evaluation.channels,
        max_bracket_gap_hours=parameters.max_bracket_gap_hours,
        assay_origins=assay_origins,
        sample_share_end=closing if productivity else None,
        species_by_role={
            names.get(role, role): code
            for role, code in role_species.items()
            if role in CONCENTRATION_ROLES and role != count_role
        },
        delivery_roles={names.get(role, role): given for role, given in SPECIES_ROLES.items()},
        gas_totals=evaluation.gas_totals,
    )
    if isinstance(record, Refusal):
        return refused(admitted.result, record, _refusal_role(record, admitted.result))

    def reduce(given: ReactorRecord) -> BalanceReduction | Refusal:
        if isinstance(calculation, ProductivityCalculation):
            return reduce_productivity(evaluation, given, *admitted.bounds, calculation)
        reducer = definition.reduce
        assert reducer is not None
        return reducer(given, *admitted.bounds, parameters)

    if isinstance(calculation, SpecificRateCalculation):
        species = role_species.get("species")
        reduced = reduce_specific_rate(
            record,
            *admitted.bounds,
            calculation,
            admitted.censored_assays,
            unit,
            evaluation.species.get(species) if species is not None else None,
        )
    elif admitted.censored_assays and censored_role is not None:
        reduced = reduce_bounded(
            record,
            calculation.method,
            parameters,
            admitted.bounds,
            names.get(censored_role, censored_role),
            admitted.censored_assays,
            reduce,
        )
    else:
        reduced = reduce(record)
    result = evaluation.account_for_record(admitted.result, record, reduced)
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
        productivity=reduced.productivity,
        viable_cell_integrals=reduced.viable_cell_integrals,
    )
