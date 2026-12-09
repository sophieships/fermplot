"""Evaluate an element closure of an open reactor from a version 2 spec's species entries.

The arithmetic is ``reactor_elements``'. This module keys each entry's included readings
by the species its metrics name, hands them to the closure and turns a partial closure and
every refusal into a no-result reason (``docs/contracts/scientific-specifications.md``,
"Closures").
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from uuid import UUID

from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity, balance_role_problems
from app.schemas.balance_specs import ClosureCalculation, EntryRole, ScientificSpecV2, entry_key
from app.schemas.gas_specs import CompositionGas, TotalsGas, gas_inputs
from app.services.balance.evaluator.admission import admit_inputs, one_run
from app.services.balance.evaluator.gas import fraction_inputs, gas_totals, unused_gas_inputs
from app.services.balance.evaluator.results import (
    BalanceReason,
    BalanceResult,
    account_for_record,
    refused,
)
from app.services.balance.kernel.balance import MIN_BALANCE_OBSERVATIONS
from app.services.balance.kernel.elements import (
    CARBON_DIOXIDE,
    OXYGEN,
    REQUIRED_GAS,
    ClosureEntry,
    Coverage,
    Element,
    UsedByCells,
    closure_assay_times,
    element_closure,
    element_weight,
)
from app.services.balance.kernel.gas import GasFractionRefusal
from app.services.balance.kernel.gas_record import GasTotals
from app.services.balance.kernel.record import (
    ReactorRecord,
    Series,
    SpeciesSort,
)
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.run_facts.facts import RunFacts, apply_run_facts
from app.services.scientific_methods import Outcome, RunEvaluationInput

_CHANNEL_ROLES: Mapping[Channel, EntryRole] = {
    Channel.DELIVERED: "delivered",
    Channel.REMOVED: "removed",
}


def _entries(
    spec: ScientificSpecV2,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
) -> dict[str, ClosureEntry]:
    entries: dict[str, ClosureEntry] = {}
    for entry in spec.species:
        code = identities[next(iter(entry.inputs.values())).metric_id].species
        assert code is not None, "checked by balance_role_problems"
        formula = species[code].formula
        assert formula is not None, "checked by balance_role_problems"
        entries[code] = ClosureEntry(formula, UsedByCells(species[code].used_by_cells))
    return entries


def unused_closure_species(entries: Mapping[str, ClosureEntry], element: Element) -> set[str]:
    """Identify entries that contribute no weight to the requested element."""
    return {
        code
        for code, item in entries.items()
        if code != REQUIRED_GAS.get(element) and element_weight(item.composition, element) == 0
    }


def _record(
    spec: ScientificSpecV2,
    codes: Sequence[str],
    series: Mapping[str, Series],
) -> ReactorRecord:
    held: dict[EntryRole, dict[str, Series]] = {"concentration": {}, "delivered": {}, "removed": {}}
    sorts: dict[str, SpeciesSort] = {}
    for index, (code, entry) in enumerate(zip(codes, spec.species, strict=True)):
        for role, by_species in held.items():
            if (channel := series.get(entry_key(index, role))) is not None:
                by_species[code] = channel
        if entry.sort is not None:
            sorts[code] = SpeciesSort(entry.sort)
    return ReactorRecord(
        volume=None,
        concentrations_g_per_l=held["concentration"],
        sampled_volume_l=series.get("sampled_volume"),
        delivered_g=held["delivered"],
        removed_g=held["removed"],
        sorts=sorts,
    )


def _refusal_input(
    refusal: Refusal, codes: Sequence[str], gas: GasTotals | None, result: BalanceResult
) -> str | None:
    if refusal.reason is RefusalReason.NO_VOLUME_CHANNEL or refusal.channel is Channel.VOLUME:
        return "volume"
    if refusal.channel is Channel.SAMPLED_VOLUME:
        return "sampled_volume"
    if gas is not None and refusal.species in (OXYGEN, CARBON_DIOXIDE):
        return "gas"
    if refusal.species is None or refusal.species not in codes:
        return None
    channel = refusal.channel
    role = "concentration" if channel is None else _CHANNEL_ROLES.get(channel, "concentration")
    index = codes.index(refusal.species)
    optical_density = entry_key(index, "optical_density")
    if role == "concentration" and optical_density in result.calibrations:
        return optical_density
    return entry_key(index, role)


def evaluate_closure(
    spec: ScientificSpecV2,
    inputs: Mapping[str, RunEvaluationInput],
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
    *,
    facts: RunFacts,
    channels: Mapping[UUID, Series],
) -> BalanceResult:
    """Evaluate one run's closure of one element from the spec's roles and species entries.

    ``identities`` and ``species`` are the catalogue facts ``balance_role_problems`` reads,
    and each entry is the species its metrics name. The inputs are keyed as ``spec_inputs``
    keys them, on one clock and in their basis (g/L, g or L), as for ``evaluate_balance``;
    a concentration is read per liter of broth. Optical density is in the metric's
    canonical unit. A gas form gives oxygen's delivered and
    carbon dioxide's removed series, except to a nitrogen closure, which reads no gas. A
    closure that lacks a term its element requires is ``partial_coverage`` and keeps its
    terms. A refusal gives the reason and role of the input that decided it. A gas
    fraction range refusal gives the fraction or inlet line role, and other gas ledger
    refusals give ``gas``.

    Raises:
        ValueError: the spec is not a closure, a metric does not fit its input, or the
            inputs contradict the spec or each other as for ``evaluate_balance``.
        KeyError: the catalogue facts lack a metric or a species the spec reads.
    """
    calculation = spec.calculation
    if not isinstance(calculation, ClosureCalculation):
        raise ValueError(f"{calculation.method} is not evaluated by evaluate_closure")
    problems = balance_role_problems(spec, identities, species)
    if problems:
        raise ValueError(f"the metrics do not fit the spec: {problems}")
    entries = _entries(spec, identities, species)
    codes = list(entries)
    empty = BalanceResult(
        run_id=one_run(spec, inputs),
        method=calculation.method,
        outcome=Outcome.MISSING,
        accounting={},
        interval_withheld="not_propagated_through_balance",
        operation_mode=facts.operation_mode,
    )
    facts.check_run(empty.run_id)
    element = Element(calculation.parameters.element)
    gap = calculation.parameters.max_bracket_gap_hours
    offline = {
        entry_key(index, role)
        for index in range(len(codes))
        for role in ("concentration", "optical_density")
    }
    unused_species = unused_closure_species(entries, element)
    unused = {
        entry_key(index, role)
        for index, code in enumerate(codes)
        if code in unused_species
        for role in spec.species[index].inputs
    }
    if element is Element.NITROGEN and spec.gas is not None:
        unused.update(gas_inputs(spec.gas))
    elif isinstance(spec.gas, CompositionGas):
        unused.update(unused_gas_inputs(spec.gas))
    admitted = admit_inputs(
        empty,
        spec,
        inputs,
        offline=offline,
        unused=unused,
        dimensionless=set() if spec.gas is None else fraction_inputs(spec.gas),
        calibrations=facts.calibrations,
    )
    if isinstance(admitted, BalanceResult):
        return admitted
    record = _record(spec, codes, admitted.series)
    bounds = admitted.bounds
    withdrawals = facts.withdrawals_for(record.sampled_volume_l)
    if (harvest := withdrawals.final_harvest_hours) is not None:
        bounds = (bounds[0], min(bounds[1], harvest))
    assay_times = (
        closure_assay_times(record, entries, element, *bounds)
        if element is not Element.NITROGEN
        and spec.gas is not None
        and not isinstance(spec.gas, TotalsGas)
        else []
    )
    gas = None
    if (
        spec.gas is not None
        and element is not Element.NITROGEN
        and (isinstance(spec.gas, TotalsGas) or len(assay_times) >= MIN_BALANCE_OBSERVATIONS)
    ):
        gas = gas_totals(
            spec.gas,
            admitted.series,
            identities,
            max_bracket_gap_hours=gap,
            assay_times=assay_times,
        )
        if isinstance(gas, Refusal):
            role = f"gas.{gas.path}" if isinstance(gas, GasFractionRefusal) else "gas"
            return refused(admitted.result, gas, role)
        record = replace(
            record,
            delivered_g={**record.delivered_g, OXYGEN: gas.net_oxygen_uptake_g},
            removed_g={**record.removed_g, CARBON_DIOXIDE: gas.net_carbon_dioxide_release_g},
            sorts={
                **record.sorts,
                OXYGEN: SpeciesSort.FLOW_ONLY,
                CARBON_DIOXIDE: SpeciesSort.FLOW_ONLY,
            },
        )
        for code in (OXYGEN, CARBON_DIOXIDE):
            formula = species[code].formula
            assert formula is not None, "checked by balance_role_problems"
            entries[code] = ClosureEntry(formula)
    record = apply_run_facts(
        record,
        facts,
        channels,
        max_bracket_gap_hours=gap,
        species_by_role={code: code for code in codes},
        delivery_roles={code: entry_key(index, "delivered") for index, code in enumerate(codes)},
        unused_species=unused_species,
        gas_totals=gas,
    )
    if isinstance(record, Refusal):
        return refused(admitted.result, record, _refusal_input(record, codes, gas, admitted.result))
    result = account_for_record(admitted.result, record)
    closure = element_closure(
        record,
        entries,
        element,
        *admitted.bounds,
        absent=spec.absent_gases,
        max_bracket_gap_hours=gap,
    )
    if isinstance(closure, Refusal):
        return refused(result, closure, _refusal_input(closure, codes, gas, result))
    result = replace(
        result,
        actual_start_hours=closure.start_hours,
        actual_end_hours=closure.end_hours,
        closure=closure,
        gas=gas,
    )
    if closure.coverage is Coverage.PARTIAL:
        return replace(result, reason=BalanceReason.PARTIAL_COVERAGE)
    if closure.totals.closure_withheld is not None:
        return refused(result, Refusal(closure.totals.closure_withheld), None)
    return replace(result, outcome=Outcome.VALUE, value=closure.totals.closure)
