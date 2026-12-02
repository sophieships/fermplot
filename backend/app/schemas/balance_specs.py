"""Version 2 specs: a quantity of an open reactor read from several inputs, and its role checks."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Literal, NamedTuple, get_args
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator, model_validator

from app.core.composition import Formula
from app.core.gas_references import MOLAR_FLOW_ROOT
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.schemas.common import Closed, FiniteNumber
from app.schemas.gas_specs import EXCHANGE_SPECIES, GasFormSpec, gas_inputs
from app.schemas.scientific_specs import (
    AllWindow,
    IntervalWindow,
    PhaseWindow,
    SpecInput,
    SpecSelection,
)
from app.schemas.species import UsedByCells

BalanceMethodName = Literal["net_formation:v1", "yield:v1", "growth_rate_on_amounts:v1"]
ClosureMethodName = Literal["closure:v1"]
MassClosureMethodName = Literal["mass_closure:v1"]
BalanceMethod = BalanceMethodName | ClosureMethodName | MassClosureMethodName
EntryRole = Literal["concentration", "delivered", "removed"]
Gas = Literal["oxygen", "carbon_dioxide"]
BalanceRole = Literal[
    "volume",
    "sampled_volume",
    "concentration",
    "delivered",
    "formed_concentration",
    "formed_delivered",
    "consumed_concentration",
    "consumed_delivered",
    "vessel_mass",
    "density",
    "mass_removed",
    "oxygen_uptake",
    "carbon_dioxide_release",
]

BalanceWindow = Annotated[AllWindow | IntervalWindow | PhaseWindow, Field(discriminator="kind")]

_REQUIRED_ROLES: Mapping[BalanceMethod, frozenset[BalanceRole]] = {
    "net_formation:v1": frozenset({"volume", "concentration"}),
    "yield:v1": frozenset({"volume", "formed_concentration", "consumed_concentration"}),
    "growth_rate_on_amounts:v1": frozenset({"volume", "concentration"}),
    "closure:v1": frozenset({"volume"}),
    "mass_closure:v1": frozenset(),
}
_OPTIONAL_ROLES: Mapping[BalanceMethod, frozenset[BalanceRole]] = {
    "net_formation:v1": frozenset({"sampled_volume", "delivered"}),
    "yield:v1": frozenset({"sampled_volume", "formed_delivered", "consumed_delivered"}),
    "growth_rate_on_amounts:v1": frozenset({"sampled_volume"}),
    "closure:v1": frozenset({"sampled_volume"}),
    "mass_closure:v1": frozenset(
        {"sampled_volume", "mass_removed", "oxygen_uptake", "carbon_dioxide_release"}
    ),
}
_ROLE_QUANTITY_KINDS: Mapping[BalanceRole, str] = {
    "volume": "volume",
    "sampled_volume": "cumulative_volume_withdrawn",
    "concentration": "concentration",
    "delivered": "cumulative_amount_delivered",
    "formed_concentration": "concentration",
    "formed_delivered": "cumulative_amount_delivered",
    "consumed_concentration": "concentration",
    "consumed_delivered": "cumulative_amount_delivered",
    "vessel_mass": "vessel_mass",
    "density": "density",
    "mass_removed": "cumulative_amount_removed",
    "oxygen_uptake": "cumulative_net_gas_exchange",
    "carbon_dioxide_release": "cumulative_net_gas_exchange",
}
SPECIES_ROLES: Mapping[BalanceRole, BalanceRole] = {
    "concentration": "delivered",
    "formed_concentration": "formed_delivered",
    "consumed_concentration": "consumed_delivered",
}
_ENTRY_QUANTITY_KINDS: Mapping[EntryRole, str] = {
    "concentration": "concentration",
    "delivered": "cumulative_amount_delivered",
    "removed": "cumulative_amount_removed",
}


class BalanceSelection(SpecSelection):
    """Window and quality that admit every input's candidates; no event window."""

    window: BalanceWindow = Field(default_factory=AllWindow)


class BalanceParameters(Closed):
    """The widest gap between consecutive online readings a value or an integral spans."""

    max_bracket_gap_hours: FiniteNumber

    @field_validator("max_bracket_gap_hours")
    @classmethod
    def _not_negative(cls, value: float) -> float:
        if value < 0:
            raise ValueError("max_bracket_gap_hours must not be negative")
        return value


class BalanceCalculation(Closed):
    """One balance method with its bracket gap, which has no default."""

    method: BalanceMethodName
    parameters: BalanceParameters


class ClosureParameters(BalanceParameters):
    """The element a closure counts, with the bracket gap every balance method has."""

    element: Literal["carbon", "nitrogen", "electrons"]


class ClosureCalculation(Closed):
    """``closure:v1``: of one element, what stayed and left over what went in."""

    method: ClosureMethodName
    parameters: ClosureParameters


class ClosureDensityConstant(Closed):
    """A declared density in g/L with its source."""

    constant: Annotated[FiniteNumber, Field(gt=0)]
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ClosureDensityValue(Closed):
    """A measured density in g/L with the interval it covers."""

    g_per_l: Annotated[FiniteNumber, Field(gt=0)]
    window: IntervalWindow


class MassClosureParameters(BalanceParameters):
    """The independent mass basis and density declaration for a mass closure."""

    volume_source: Literal["measured", "weight_over_density", "controller", "reconstructed"]
    volume_reading: Literal["ungassed_volume", "gassed_level"] | None = None
    tare_g: Annotated[FiniteNumber, Field(ge=0)] | None = None
    density: ClosureDensityConstant | ClosureDensityValue | None = None

    @model_validator(mode="after")
    def _volume_declaration(self) -> MassClosureParameters:
        if (self.volume_source == "weight_over_density") != (self.tare_g is not None):
            raise ValueError("only weight_over_density requires tare_g (0 for a tared scale)")
        if (self.volume_source == "measured") != (self.volume_reading is not None):
            raise ValueError("only measured volume requires volume_reading")
        return self


class MassClosureCalculation(Closed):
    """``mass_closure:v1``: calculated over independently measured end mass."""

    method: MassClosureMethodName
    parameters: MassClosureParameters


class SpeciesEntry(Closed):
    """One species of a closure: up to three inputs, whose metrics name the species.

    An entry with no concentration declares its sort, ``flow_only`` or ``unassayed``;
    neither is assumed, and an entry with a concentration declares none.
    """

    inputs: dict[EntryRole, SpecInput] = Field(min_length=1)
    sort: Literal["flow_only", "unassayed"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _sort_fits_the_inputs(self) -> SpeciesEntry:
        if "concentration" in self.inputs and self.sort is not None:
            raise ValueError("an entry with a concentration declares no sort")
        if "concentration" not in self.inputs and self.sort is None:
            raise ValueError("an entry with no concentration declares flow_only or unassayed")
        return self


class ScientificSpecV2(Closed):
    """A quantity of an open reactor read from several inputs: one per role, and the species.

    Only ``closure:v1`` reads ``species``. Both closures read ``absent_gases`` and ``gas``.
    A mass closure reads ``solutions``, keyed by solution name. A gas declared
    absent counts as zero, and a spec with a gas form declares none absent. A field left
    at its default is left out of the dump, so a stored spec keeps its digest when a new
    optional field arrives.
    """

    schema_version: Literal[2]
    inputs: dict[BalanceRole, SpecInput]
    species: tuple[SpeciesEntry, ...] = Field(default=(), exclude_if=lambda v: not v)
    solutions: dict[Annotated[str, Field(min_length=1, pattern=r"^[^.]+$")], SpecInput] = Field(
        default_factory=dict, exclude_if=lambda v: not v
    )
    absent_gases: tuple[Gas, ...] = Field(default=(), exclude_if=lambda v: not v)
    gas: GasFormSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    selection: BalanceSelection = Field(default_factory=BalanceSelection)
    calculation: Annotated[
        BalanceCalculation | ClosureCalculation | MassClosureCalculation,
        Field(discriminator="method"),
    ]

    @field_validator("schema_version", mode="before")
    @classmethod
    def _integer_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema_version must be the integer 2")
        return value

    @model_validator(mode="after")
    def _roles_fit_the_method(self) -> ScientificSpecV2:
        method = self.calculation.method
        required = _REQUIRED_ROLES[method]
        if isinstance(self.calculation, MassClosureCalculation):
            required = self._mass_roles(self.calculation.parameters)
        elif self.solutions:
            raise ValueError(f"{method} reads no solutions")
        missing = sorted(required - self.inputs.keys())
        if missing:
            raise ValueError(f"{method} needs the roles {', '.join(missing)}")
        unread = sorted(self.inputs.keys() - required - _OPTIONAL_ROLES[method])
        if unread:
            raise ValueError(f"{method} does not read the roles {', '.join(unread)}")
        if method not in ("closure:v1", "mass_closure:v1") and (
            self.species or self.absent_gases or self.gas
        ):
            raise ValueError(f"{method} reads no species list, absent gas or gas form")
        if method == "closure:v1" and not self.species:
            raise ValueError("closure:v1 needs a species list")
        if len(set(self.absent_gases)) != len(self.absent_gases):
            raise ValueError("absent_gases must not repeat a gas")
        if self.gas is not None and self.absent_gases:
            raise ValueError("a spec with a gas form declares no gas absent")
        return self

    def _mass_roles(self, parameters: MassClosureParameters) -> frozenset[BalanceRole]:
        if self.species:
            raise ValueError("mass_closure:v1 reads no species list")
        for role, gas in EXCHANGE_SPECIES.items():
            if role in self.inputs and (gas in self.absent_gases or self.gas is not None):
                raise ValueError(f"{role} is given along with a gas form or declared absent")
        roles: set[BalanceRole] = {
            "vessel_mass" if parameters.volume_source == "weight_over_density" else "volume"
        }
        if parameters.volume_source in ("weight_over_density", "measured"):
            if parameters.density is None:
                roles.add("density")
        elif parameters.density is not None:
            raise ValueError("density requires an independent volume source")
        return frozenset(roles)


def entry_key(index: int, role: EntryRole) -> str:
    """Return the key of a species entry's input."""
    return f"species.{index}.{role}"


def spec_inputs(spec: ScientificSpecV2) -> dict[str, SpecInput]:
    """Return every input in evaluator order: roles, species entries, solutions, then gas."""
    keyed: dict[str, SpecInput] = {
        role: spec.inputs[role] for role in get_args(BalanceRole) if role in spec.inputs
    }
    for index, entry in enumerate(spec.species):
        for role in get_args(EntryRole):
            if role in entry.inputs:
                keyed[entry_key(index, role)] = entry.inputs[role]
    keyed.update({f"solutions.{name}": given for name, given in spec.solutions.items()})
    if spec.gas is not None:
        keyed |= {key: given.spec_input for key, given in gas_inputs(spec.gas).items()}
    return keyed


class MetricIdentity(NamedTuple):
    """The catalogue facts a balance input is checked against.

    ``molar`` marks a metric held in a molar unit, which the caller converts to grams
    through its species' formula with ``mass_from_amount``.
    ``canonical_symbol`` identifies the unit in which the metric's values are held.
    """

    quantity_kind: str | None
    species: str | None
    molar: bool = False
    canonical_symbol: str | None = None


class SpeciesIdentity(NamedTuple):
    """The catalogue facts of a species a closure weighs."""

    formula: Formula | None
    used_by_cells: UsedByCells


_NO_SPECIES: Mapping[str, SpeciesIdentity] = MappingProxyType({})


def _kind_problem(identity: MetricIdentity, *kinds: str) -> str | None:
    if identity.quantity_kind in kinds:
        return None
    needed = " or ".join(kinds)
    return f"needs a {needed} metric, not {identity.quantity_kind or 'an unclassified one'}"


def _formula_problem(code: str | None, species: Mapping[str, SpeciesIdentity]) -> str | None:
    if code is None:
        return "names no species"
    return f"species {code} has no formula" if species[code].formula is None else None


def balance_role_problems(
    spec: ScientificSpecV2,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity] = _NO_SPECIES,
) -> dict[str, str]:
    """Return why each input's metric does not fit; empty when every input fits.

    A role needs a metric of its quantity kind, a species' concentration and delivered
    metrics name one species, and a yield's formed and consumed species differ. A metric
    held in a molar unit needs a species with a formula. The species entries are checked
    by ``_entry_problems`` and the gas form by ``_gas_problems``.

    Raises:
        KeyError: ``identities`` lacks a metric the spec names, or ``species`` a species
            whose formula a check reads.
    """
    found = {role: identities[spec_input.metric_id] for role, spec_input in spec.inputs.items()}
    problems: dict[str, str] = {
        role: problem
        for role, identity in found.items()
        if (problem := _kind_problem(identity, _ROLE_QUANTITY_KINDS[role])) is not None
    }
    if isinstance(spec.calculation, MassClosureCalculation):
        for role, gas in EXCHANGE_SPECIES.items():
            if role in found and role not in problems and found[role].species != gas:
                problems[role] = f"needs an exchange metric for {gas}"
        for name, given in spec.solutions.items():
            if problem := _kind_problem(identities[given.metric_id], "cumulative_mass_delivered"):
                problems[f"solutions.{name}"] = problem
        return problems | _gas_problems(spec, identities, species)
    fitting = found.keys() - problems.keys()
    for concentration, delivered in SPECIES_ROLES.items():
        if {concentration, delivered} <= fitting:
            expected, actual = found[concentration].species, found[delivered].species
            if actual != expected:
                problems[delivered] = f"is species {actual}, but {concentration} is {expected}"
    if {"formed_concentration", "consumed_concentration"} <= fitting:
        formed = found["formed_concentration"].species
        if found["consumed_concentration"].species == formed:
            problems["consumed_concentration"] = f"is species {formed}, the species formed"
    for role in fitting - problems.keys():
        if found[role].molar and (problem := _formula_problem(found[role].species, species)):
            problems[role] = f"is held in a molar unit, and {problem}"
    problems |= _entry_problems(spec, identities, species)
    return problems | _gas_problems(spec, identities, species)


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
            if (problem := _kind_problem(identity, _ENTRY_QUANTITY_KINDS[role])) is not None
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
        if problem := _formula_problem(code, species):
            problems[key] = problem
        elif code in spec.absent_gases:
            problems[key] = f"is species {code}, which the spec declares absent"
        elif spec.gas is not None and code in EXCHANGE_SPECIES.values():
            problems[key] = f"is species {code}, which the gas form gives"
        elif code == "carbon_dioxide" and "delivered" in entry.inputs:
            problems[entry_key(index, "delivered")] = (
                "carbon dioxide has no delivered input: its removed term is net of the inlet"
            )
    return problems


def _gas_problems(
    spec: ScientificSpecV2,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
) -> dict[str, str]:
    """Key each gas input's problem by its ``gas.<path>``; a gas without a formula by ``gas``.

    A flow binds a process flow of its direction held in mol/h. Each fraction, rate or
    total binds a metric of its kind that names its gas.
    """
    if spec.gas is None:
        return {}
    problems: dict[str, str] = {}
    for key, needed in gas_inputs(spec.gas).items():
        identity = identities[needed.spec_input.metric_id]
        canonical = identity.canonical_symbol
        if problem := _kind_problem(identity, *needed.kinds):
            problems[key] = problem
        elif identity.quantity_kind in GAS_FLOW_KINDS and canonical != MOLAR_FLOW_ROOT:
            actual = repr(canonical) if canonical else "no unit"
            problems[key] = f"needs canonical unit {MOLAR_FLOW_ROOT}, found {actual}"
        elif identity.species != needed.species:
            problems[key] = f"is species {identity.species}, not {needed.species}"
    if isinstance(spec.calculation, ClosureCalculation):
        for code in EXCHANGE_SPECIES.values():
            if problem := _formula_problem(code, species):
                problems["gas"] = problem
    return problems
