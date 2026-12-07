"""Version 2 specs: a quantity of an open reactor read from several inputs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal, get_args

from pydantic import Field, StringConstraints, field_validator, model_validator

from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed, FiniteNumber, ResponseModel
from app.schemas.gas_specs import EXCHANGE_SPECIES, GasFormSpec, gas_inputs
from app.schemas.run_volumes import VolumeSourceName
from app.schemas.scientific_specs import (
    AllWindow,
    AmountMethodName,
    BalanceMethod,
    ClosureMethodName,
    EventSpanWindow,
    IntervalWindow,
    MassClosureMethodName,
    PhaseWindow,
    SpecificRateMethodName,
    SpecInput,
    SpecSelection,
)

BalanceMethodName = AmountMethodName | SpecificRateMethodName
SpecificRateDirection = Literal["formation", "consumption"]
EntryRole = Literal["concentration", "optical_density", "delivered", "removed"]
Gas = Literal["oxygen", "carbon_dioxide"]
BalanceRole = Literal[
    "volume",
    "sampled_volume",
    "concentration",
    "delivered",
    "formed_concentration",
    "formed_optical_density",
    "formed_delivered",
    "consumed_concentration",
    "consumed_delivered",
    "vessel_mass",
    "density",
    "mass_removed",
    "oxygen_uptake",
    "carbon_dioxide_release",
    "species",
    "biomass",
]

BalanceWindow = Annotated[
    AllWindow | IntervalWindow | PhaseWindow | EventSpanWindow, Field(discriminator="kind")
]

REQUIRED_ROLES: Mapping[BalanceMethod, frozenset[BalanceRole]] = {
    "net_formation:v1": frozenset({"concentration"}),
    "yield:v1": frozenset({"formed_concentration", "consumed_concentration"}),
    "growth_rate_on_amounts:v1": frozenset({"concentration"}),
    "specific_rate:v1": frozenset({"species", "biomass"}),
    "mean_specific_rate:v1": frozenset({"species", "biomass"}),
    "closure:v1": frozenset(),
    "mass_closure:v1": frozenset(),
}
OPTIONAL_ROLES: Mapping[BalanceMethod, frozenset[BalanceRole]] = {
    "net_formation:v1": frozenset({"sampled_volume", "delivered"}),
    "yield:v1": frozenset(
        {"sampled_volume", "formed_optical_density", "formed_delivered", "consumed_delivered"}
    ),
    "growth_rate_on_amounts:v1": frozenset({"sampled_volume"}),
    "specific_rate:v1": frozenset({"sampled_volume", "delivered"}),
    "mean_specific_rate:v1": frozenset({"sampled_volume", "delivered"}),
    "closure:v1": frozenset({"sampled_volume"}),
    "mass_closure:v1": frozenset(
        {"sampled_volume", "mass_removed", "oxygen_uptake", "carbon_dioxide_release"}
    ),
}
SPECIES_ROLES: Mapping[BalanceRole, BalanceRole] = {
    "concentration": "delivered",
    "formed_concentration": "formed_delivered",
    "consumed_concentration": "consumed_delivered",
    "species": "delivered",
}
CONCENTRATION_ROLES = SPECIES_ROLES.keys() | {"biomass"}
OPTICAL_DENSITY_ROLES: Mapping[BalanceRole, BalanceRole] = {
    "formed_optical_density": "formed_concentration",
}

INDEPENDENT_VOLUME_SOURCES = ("weight_over_density", "measured")


def mass_closure_roles(
    volume_source: VolumeSourceName, density_declared: bool
) -> frozenset[BalanceRole]:
    """Return the required inputs for the closure's volume and density declarations."""
    roles: set[BalanceRole] = {
        "vessel_mass" if volume_source == "weight_over_density" else "volume"
    }
    if volume_source in INDEPENDENT_VOLUME_SOURCES:
        if not density_declared:
            roles.add("density")
    elif density_declared:
        raise ValueError("density requires an independent volume source")
    return frozenset(roles)


class BalanceSelection(SpecSelection):
    """Quality and a whole run or closed interval for every input."""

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

    method: AmountMethodName
    parameters: BalanceParameters


class SpecificRateParameters(BalanceParameters):
    """Which sign of net species change the specific rate measures."""

    direction: SpecificRateDirection


class SpecificRateCalculation(Closed):
    """Species turnover per integrated biomass amount."""

    method: SpecificRateMethodName
    parameters: SpecificRateParameters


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

    volume_source: VolumeSourceName
    volume_reading: Literal["ungassed_volume", "gassed_level"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    tare_g: Annotated[FiniteNumber, Field(ge=0)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    density: ClosureDensityConstant | ClosureDensityValue | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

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
    """Inputs whose metrics name one species of a closure.

    A concentration or optical density measures the species. An unmeasured entry
    declares its sort, ``flow_only`` or ``unassayed``. A measured entry declares no sort.
    """

    inputs: dict[EntryRole, SpecInput] = Field(min_length=1)
    sort: Literal["flow_only", "unassayed"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _sort_fits_the_inputs(self) -> SpeciesEntry:
        measured = bool({"concentration", "optical_density"} & self.inputs.keys())
        if measured and self.sort is not None:
            measurement = "a concentration" if "concentration" in self.inputs else "optical density"
            raise ValueError(f"an entry with {measurement} declares no sort")
        if not measured and self.sort is None:
            raise ValueError("an entry with no concentration declares flow_only or unassayed")
        return self


@choice_bearing()
class ScientificSpecV2(Closed, ResponseModel):
    """A quantity of an open reactor read from several inputs: one per role, and the species.

    Only ``closure:v1`` reads ``species``. Both closures read ``absent_gases`` and ``gas``.
    A mass closure reads ``solutions``, keyed by solution name. A gas declared
    absent counts as zero, and a spec with a gas form declares none absent. A field left
    at its default is left out of the dump, so a stored spec keeps its digest when a new
    optional field arrives.
    """

    schema_version: Annotated[Literal[2], NotAChoice("Identifies the specification format.")]
    inputs: dict[BalanceRole, SpecInput]
    species: tuple[SpeciesEntry, ...] = Field(default=(), exclude_if=lambda v: not v)
    solutions: dict[Annotated[str, Field(min_length=1, pattern=r"^[^.]+$")], SpecInput] = Field(
        default_factory=dict, exclude_if=lambda v: not v
    )
    absent_gases: tuple[Gas, ...] = Field(default=(), exclude_if=lambda v: not v)
    gas: GasFormSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    selection: BalanceSelection = Field(default_factory=BalanceSelection)
    calculation: Annotated[
        BalanceCalculation | SpecificRateCalculation | ClosureCalculation | MassClosureCalculation,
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
        required = REQUIRED_ROLES[method]
        if isinstance(self.calculation, MassClosureCalculation):
            required = self._mass_roles(self.calculation.parameters)
        elif self.solutions:
            raise ValueError(f"{method} reads no solutions")
        substituted = {
            concentration
            for role, concentration in OPTICAL_DENSITY_ROLES.items()
            if role in self.inputs
        }
        missing = sorted(required - self.inputs.keys() - substituted)
        if missing:
            raise ValueError(f"{method} needs the roles {', '.join(missing)}")
        unread = sorted(self.inputs.keys() - required - OPTIONAL_ROLES[method])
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
        return mass_closure_roles(parameters.volume_source, parameters.density is not None)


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


def optical_density_keys(spec: ScientificSpecV2) -> dict[str, str]:
    """Map each optical density input to the key of its calibrated concentration."""
    pairs: dict[str, str] = {
        role: concentration
        for role, concentration in OPTICAL_DENSITY_ROLES.items()
        if role in spec.inputs
    }
    pairs.update(
        (entry_key(index, "optical_density"), entry_key(index, "concentration"))
        for index, entry in enumerate(spec.species)
        if "optical_density" in entry.inputs
    )
    return pairs
