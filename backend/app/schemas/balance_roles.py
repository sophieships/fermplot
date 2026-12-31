"""The catalogue facts a version 2 spec's inputs are checked against, and the role checks."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Literal, NamedTuple
from uuid import UUID

from app.core.composition import Formula
from app.core.gas_references import MOLAR_FLOW_ROOT
from app.core.quantity_kinds import CELL_DENSITY_ROOT, GAS_FLOW_KINDS, QuantityKind
from app.schemas.balance_specs import (
    OPTICAL_DENSITY_ROLES,
    SPECIES_ROLES,
    BalanceRole,
    ClosureCalculation,
    EntryRole,
    MassClosureCalculation,
    ScientificSpecV2,
    SpecificRateCalculation,
    entry_key,
)
from app.schemas.gas_specs import EXCHANGE_SPECIES, GAS_INPUT_UNITS, GasFormSpec, gas_inputs
from app.schemas.species import UsedByCells

BALANCE_INPUT_UNITS = {
    **GAS_INPUT_UNITS,
    "concentration": "g/L",
    "cumulative_volume_withdrawn": "L",
    "cumulative_volume_delivered": "L",
    "cumulative_amount_delivered": "g",
    "cumulative_amount_removed": "g",
    "cumulative_mass_delivered": "g",
    "bottle_mass": "g",
    "vessel_mass": "g",
    "density": "g/L",
}


ROLE_QUANTITY_KINDS: Mapping[BalanceRole, QuantityKind] = {
    "volume": "volume",
    "sampled_volume": "cumulative_volume_withdrawn",
    "concentration": "concentration",
    "delivered": "cumulative_amount_delivered",
    "formed_concentration": "concentration",
    "formed_optical_density": "optical_density",
    "formed_delivered": "cumulative_amount_delivered",
    "consumed_concentration": "concentration",
    "consumed_delivered": "cumulative_amount_delivered",
    "oxygen_uptake": "cumulative_net_gas_exchange",
    "carbon_dioxide_release": "cumulative_net_gas_exchange",
    "species": "concentration",
    "biomass": "concentration",
}
ENTRY_QUANTITY_KINDS: Mapping[EntryRole, QuantityKind] = {
    "concentration": "concentration",
    "optical_density": "optical_density",
    "delivered": "cumulative_amount_delivered",
    "removed": "cumulative_amount_removed",
}


class MetricIdentity(NamedTuple):
    """The catalogue facts a balance input is checked against.

    ``molar`` marks a metric held in a molar unit, which the caller converts to grams
    through its species' formula with ``mass_from_amount``.
    ``canonical_symbol`` identifies the metric's canonical unit or its cell density root.
    """

    quantity_kind: str | None
    species: str | None
    molar: bool = False
    canonical_symbol: str | None = None

    @property
    def cell_density(self) -> bool:
        """Identify the cell-density dimension of the metric's unit."""
        return self.canonical_symbol == CELL_DENSITY_ROOT


class SpeciesIdentity(NamedTuple):
    """The catalogue facts of a species a closure weighs."""

    formula: Formula | None
    used_by_cells: UsedByCells


_NO_SPECIES: Mapping[str, SpeciesIdentity] = MappingProxyType({})
type UnitCheck = Callable[[UUID, str], bool]
CellSpecificUnit = Literal["pg/cell/day", "pmol/cell/day"]


def cell_biomass_role(spec: ScientificSpecV2) -> BalanceRole | None:
    """Return the role that can supply viable cell density for this calculation."""
    if spec.calculation.method == "growth_rate_on_amounts:v1":
        return "concentration"
    if isinstance(spec.calculation, SpecificRateCalculation) or (
        spec.calculation.method == "viable_cell_integrals:v1"
    ):
        return "biomass"
    return None


def cell_rate_unit(
    spec: ScientificSpecV2,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
) -> CellSpecificUnit | None:
    """Return the reporting unit when a specific rate uses cell-count exposure."""
    if not isinstance(spec.calculation, SpecificRateCalculation) or not (
        identities[spec.inputs["biomass"].metric_id].cell_density
    ):
        return None
    numerator = identities[spec.inputs["species"].metric_id].species
    identity = species.get(numerator) if numerator is not None else None
    return (
        "pmol/cell/day" if identity is not None and identity.formula is not None else "pg/cell/day"
    )


def _kind_problem(identity: MetricIdentity, *kinds: str) -> str | None:
    if identity.quantity_kind in kinds:
        return None
    needed = " or ".join(kinds)
    return f"needs a {needed} metric, not {identity.quantity_kind or 'an unclassified one'}"


def _formula_problem(code: str | None, species: Mapping[str, SpeciesIdentity]) -> str | None:
    if code is None:
        return "names no species"
    identity = species.get(code)
    return (
        f"species {code} has no formula" if identity is None or identity.formula is None else None
    )


def balance_role_problems(
    spec: ScientificSpecV2,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity] = _NO_SPECIES,
    *,
    unit_check: UnitCheck | None = None,
) -> dict[str, str]:
    """Return why each input's metric does not fit; empty when every input fits.

    A role needs a metric of its quantity kind. A yield's formed optical density,
    concentration and delivery name one species, and its consumed species differs.
    Other concentration and delivery pairs also name one species. A metric held in a
    molar unit needs a species with a formula. The species entries are checked by
    ``_entry_problems`` and the gas form by ``_gas_problems``.

    Raises:
        KeyError: ``identities`` lacks a metric the spec names.
    """
    found = {role: identities[spec_input.metric_id] for role, spec_input in spec.inputs.items()}
    problems: dict[str, str] = {
        role: problem
        for role, identity in found.items()
        if (problem := _kind_problem(identity, ROLE_QUANTITY_KINDS[role])) is not None
    }
    if isinstance(spec.calculation, MassClosureCalculation):
        for role, gas in EXCHANGE_SPECIES.items():
            if role not in found or role in problems:
                continue
            if found[role].species != gas:
                problems[role] = f"needs an exchange metric for {gas}"
            elif (
                problem := _gas_unit_problem(spec.inputs[role].metric_id, found[role], unit_check)
            ) is not None:
                problems[role] = problem
        return problems | _gas_problems(spec, identities, species, unit_check)
    fitting = found.keys() - problems.keys()
    if spec.calculation.method == "volumetric_productivity:v1" and found[
        "concentration"
    ].species in (None, ""):
        problems.setdefault("concentration", "needs a metric that names a species")
    biomass_role = cell_biomass_role(spec)
    if (
        biomass_role is not None
        and biomass_role in fitting
        and found[biomass_role].cell_density
        and found[biomass_role].species != "viable_cells"
    ):
        problems[biomass_role] = "cell density is supported only for viable-cell biomass"
    if spec.calculation.method == "viable_cell_integrals:v1" and not found["biomass"].cell_density:
        problems.setdefault("biomass", "needs a viable cell density unit")
    for concentration, delivered in SPECIES_ROLES.items():
        if {concentration, delivered} <= fitting:
            expected, actual = found[concentration].species, found[delivered].species
            if actual != expected:
                problems[delivered] = f"is species {actual}, but {concentration} is {expected}"
    if {"formed_concentration", "consumed_concentration"} <= fitting:
        formed = found["formed_concentration"].species
        if found["consumed_concentration"].species == formed:
            problems["consumed_concentration"] = f"is species {formed}, the species formed"
    for optical_density, concentration in OPTICAL_DENSITY_ROLES.items():
        if optical_density not in fitting:
            continue
        formed = found[optical_density].species
        for paired in (concentration, SPECIES_ROLES[concentration]):
            if paired in fitting and (expected := found[paired].species) != formed:
                problems[optical_density] = f"is species {formed}, but {paired} is {expected}"
                break
        else:
            if (
                "consumed_concentration" in fitting
                and found["consumed_concentration"].species == formed
            ):
                problems[optical_density] = f"is species {formed}, the species consumed"
    for role in fitting - problems.keys():
        if (
            found[role].molar
            and (problem := _formula_problem(found[role].species, species)) is not None
        ):
            problems[role] = f"is held in a molar unit, and {problem}"
    problems |= _entry_problems(spec, identities, species)
    return problems | _gas_problems(spec, identities, species, unit_check)


def _entry_problems(
    spec: ScientificSpecV2,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
) -> dict[str, str]:
    """Key each entry's problem by ``species.<index>``, or by its input's key.

    An entry's metrics have its inputs' kinds and name one species, which has a formula,
    is listed once, and is not a gas the spec declares absent. Carbon dioxide's removed
    term is net of the inlet, so it has no delivered input.
    """
    problems: dict[str, str] = {}
    listed: dict[str, str] = {}
    for index, entry in enumerate(spec.species):
        key = f"species.{index}"
        found = {role: identities[given.metric_id] for role, given in entry.inputs.items()}
        kinds = {
            entry_key(index, role): problem
            for role, identity in found.items()
            if (problem := _kind_problem(identity, ENTRY_QUANTITY_KINDS[role])) is not None
        }
        if kinds:
            problems |= kinds
            continue
        named = {identity.species for identity in found.values()}
        if None in named:
            problems[key] = "has a metric that names no species"
            continue
        codes = sorted(code for code in named if code is not None)
        if len(codes) > 1:
            problems[key] = f"names the species {', '.join(codes)}, not one"
            continue
        (code,) = codes
        if code in listed:
            problems[key] = f"is species {code}, as {listed[code]} is"
            continue
        listed[code] = key
        if (problem := _formula_problem(code, species)) is not None:
            problems[key] = problem
        elif code in spec.absent_gases:
            problems[key] = f"is species {code}, which the spec declares absent"
        elif spec.gas is not None and code in EXCHANGE_SPECIES.values():
            problems[key] = f"is species {code}, which the gas form gives"
        elif code == "carbon_dioxide" and "delivered" in entry.inputs:
            problems[entry_key(index, "delivered")] = (
                "carbon dioxide has no delivered input: its removed term is net of the inlet"
            )
        elif code == "carbon_dioxide" and entry.sort == "unassayed":
            problems[key] = "carbon dioxide removal requires the flow_only sort"
    return problems


def _gas_problems(
    spec: ScientificSpecV2,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
    unit_check: UnitCheck | None,
) -> dict[str, str]:
    """Key each gas input's problem by its ``gas.<path>``; a gas without a formula by ``gas``.

    A flow binds a process flow of its direction held in mol/h. Each fraction, rate or
    total binds a metric of its kind that names its gas.
    """
    if spec.gas is None:
        return {}
    problems = gas_input_problems(spec.gas, identities, unit_check=unit_check)
    if isinstance(spec.calculation, ClosureCalculation):
        for code in EXCHANGE_SPECIES.values():
            if (problem := _formula_problem(code, species)) is not None:
                problems["gas"] = problem
    return problems


def _gas_unit_problem(
    metric_id: UUID, identity: MetricIdentity, unit_check: UnitCheck | None
) -> str | None:
    canonical = identity.canonical_symbol
    actual = repr(canonical) if canonical not in (None, "") else "no unit"
    if identity.quantity_kind in GAS_FLOW_KINDS and canonical != MOLAR_FLOW_ROOT:
        return f"needs canonical unit {MOLAR_FLOW_ROOT}, found {actual}"
    target = GAS_INPUT_UNITS[identity.quantity_kind or ""]
    if unit_check is not None and not unit_check(metric_id, target):
        return f"needs a unit convertible to {target}, found {actual}"
    return None


def gas_input_problems(
    gas: GasFormSpec,
    identities: Mapping[UUID, MetricIdentity],
    *,
    unit_check: UnitCheck | None = None,
) -> dict[str, str]:
    """Identify gas inputs whose catalog role, species or calculation unit disagrees."""
    problems: dict[str, str] = {}
    for key, needed in gas_inputs(gas).items():
        identity = identities.get(needed.spec_input.metric_id)
        if identity is None:
            problems[key] = "needs an existing metric"
            continue
        if (problem := _kind_problem(identity, *needed.kinds)) is not None:
            problems[key] = problem
        elif (
            problem := _gas_unit_problem(needed.spec_input.metric_id, identity, unit_check)
        ) is not None:
            problems[key] = problem
        elif identity.species != needed.species:
            problems[key] = f"is species {identity.species}, not {needed.species}"
    return problems
