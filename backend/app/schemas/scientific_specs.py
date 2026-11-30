"""Closed, versioned selections and parameters for scientific scalar responses."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal, NamedTuple, get_args
from uuid import UUID

from pydantic import Field, StrictBool, StringConstraints, field_validator, model_validator

from app.core.quality import SelectableQuality
from app.schemas.common import Closed, FiniteNumber, ResponseModel

MethodName = Literal["min:v1", "max:v1", "sample_mean:v1", "last:v1", "event_value:v1", "rate:v1"]
BalanceMethodName = Literal["net_formation:v1", "yield:v1", "growth_rate_on_amounts:v1"]
BalanceRole = Literal[
    "volume",
    "sampled_volume",
    "concentration",
    "delivered",
    "formed_concentration",
    "formed_delivered",
    "consumed_concentration",
    "consumed_delivered",
]
SourceKind = Literal["measurements", "assay_results"]
EventSelection = Literal["exact", "prior", "next", "nearest"]
WindowKind = Literal["all", "interval", "phase", "event"]

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

# Responses default to good-only and may opt into suspect; ``bad`` never enters a new
# scientific summary, so it is not a selectable quality at all.
_QUALITY_RANK = {quality: rank for rank, quality in enumerate(get_args(SelectableQuality))}


def _unique_run_ids(cls: type, bindings: tuple[_RunBinding, ...]) -> tuple[_RunBinding, ...]:
    seen: set[UUID] = set()
    for binding in bindings:
        if binding.run_id in seen:
            raise ValueError(f"run {binding.run_id} is bound more than once")
        seen.add(binding.run_id)
    return bindings


class _RunBinding(Closed):
    """One run's explicitly chosen instance; subclasses name the instance field."""

    run_id: UUID


class RunAcquisitionBinding(_RunBinding):
    """The acquisition a run's observations are read from."""

    acquisition_id: UUID


class RunPhaseBinding(_RunBinding):
    """The process phase whose closed interval is a run's window."""

    phase_id: UUID


class RunEventBinding(_RunBinding):
    """The event instance a run's ``event_value`` is matched against."""

    event_id: UUID


class UniqueEligibleAcquisition(Closed, ResponseModel):
    """Take the single eligible acquisition per run; more than one is ambiguous."""

    policy: Literal["unique_eligible_acquisition:v1"] = "unique_eligible_acquisition:v1"


class ExplicitAcquisitions(Closed):
    """Take the acquisition bound to each run; an unbound run has no result."""

    policy: Literal["explicit_per_run:v1"]
    bindings: tuple[RunAcquisitionBinding, ...] = Field(min_length=1)

    _unique_runs = field_validator("bindings")(_unique_run_ids)


AcquisitionSelection = Annotated[
    UniqueEligibleAcquisition | ExplicitAcquisitions, Field(discriminator="policy")
]


class UniquePhaseType(Closed):
    """Take the single phase of this type per run; none or several is not a window."""

    policy: Literal["unique_phase_type:v1"]
    phase_type: Label


class ExplicitPhases(Closed):
    """Take the phase bound to each run."""

    policy: Literal["explicit_per_run:v1"]
    bindings: tuple[RunPhaseBinding, ...] = Field(min_length=1)

    _unique_runs = field_validator("bindings")(_unique_run_ids)


PhaseSelector = Annotated[UniquePhaseType | ExplicitPhases, Field(discriminator="policy")]


class UniqueEventType(Closed):
    """Take the single event of this type per run; none or several is not an instant."""

    policy: Literal["unique_event_type:v1"]
    event_type: Label


class ExplicitEvents(Closed):
    """Take the event bound to each run."""

    policy: Literal["explicit_per_run:v1"]
    bindings: tuple[RunEventBinding, ...] = Field(min_length=1)

    _unique_runs = field_validator("bindings")(_unique_run_ids)


EventSelector = Annotated[UniqueEventType | ExplicitEvents, Field(discriminator="policy")]


class AllWindow(Closed, ResponseModel):
    """Every selected observation, timed or not."""

    kind: Literal["all"] = "all"


class IntervalWindow(Closed):
    """Observations whose native time lies in the closed interval, in source-relative hours."""

    kind: Literal["interval"]
    start_hours: FiniteNumber
    end_hours: FiniteNumber

    @model_validator(mode="after")
    def _ordered(self) -> IntervalWindow:
        if self.start_hours > self.end_hours:
            raise ValueError("start_hours must not exceed end_hours")
        return self


class PhaseWindow(Closed):
    """Observations inside one closed process phase, resolved per run."""

    kind: Literal["phase"]
    phase: PhaseSelector


class EventWindow(Closed):
    """The event instant an ``event_value`` is matched against, resolved per run."""

    kind: Literal["event"]
    event: EventSelector


Window = Annotated[
    AllWindow | IntervalWindow | PhaseWindow | EventWindow, Field(discriminator="kind")
]


class SpecInput(Closed, ResponseModel):
    """Which observations are candidates: metric, source kind, acquisition, assay method."""

    metric_id: UUID
    source_kind: SourceKind
    acquisition_selection: AcquisitionSelection = Field(default_factory=UniqueEligibleAcquisition)
    assay_method: Label | None = None

    @model_validator(mode="after")
    def _assay_method_needs_assay_source(self) -> SpecInput:
        if self.assay_method is not None and self.source_kind != "assay_results":
            raise ValueError("assay_method applies only to source_kind 'assay_results'")
        return self


class SpecSelection(Closed, ResponseModel):
    """Window and quality that admit candidates, and what a run with none reports."""

    window: Window = Field(default_factory=AllWindow)
    quality: tuple[SelectableQuality, ...] = ("good",)
    missing_policy: Literal["no_result_with_reason"] = "no_result_with_reason"

    @field_validator("quality")
    @classmethod
    def _normalise_quality(
        cls, quality: tuple[SelectableQuality, ...]
    ) -> tuple[SelectableQuality, ...]:
        if not quality:
            raise ValueError("quality must name at least one quality")
        if len(set(quality)) != len(quality):
            raise ValueError("quality must not repeat a value")
        if "good" not in quality:
            raise ValueError("quality must include good; suspect may be added explicitly")
        return tuple(sorted(quality, key=_QUALITY_RANK.__getitem__))


class EmptyParameters(Closed):
    """The parameter set of a method that takes none."""


class EventValueParameters(Closed):
    """How ``event_value:v1`` matches an observation to the event instant.

    ``exact`` has tolerance 0 and the other selections need a finite positive tolerance;
    the boundary is inclusive either way.
    """

    selection: EventSelection
    tolerance_hours: FiniteNumber

    @model_validator(mode="before")
    @classmethod
    def _exact_defaults_to_zero_tolerance(cls, data: object) -> object:
        if isinstance(data, dict) and data.get("selection") == "exact":
            return {"tolerance_hours": 0.0, **data}
        return data

    @model_validator(mode="after")
    def _tolerance_matches_selection(self) -> EventValueParameters:
        if self.selection == "exact":
            if self.tolerance_hours != 0:
                raise ValueError("exact selection has tolerance_hours 0")
        elif self.tolerance_hours <= 0:
            raise ValueError(f"{self.selection} selection needs a positive tolerance_hours")
        return self


class ParameterlessCalculation(Closed, ResponseModel):
    """One of the four methods that take no parameters."""

    method: Literal["min:v1", "max:v1", "sample_mean:v1", "last:v1"]
    parameters: EmptyParameters = Field(default_factory=EmptyParameters)


class EventValueCalculation(Closed):
    """``event_value:v1`` with its matching parameters."""

    method: Literal["event_value:v1"]
    parameters: EventValueParameters


class SpecOutput(Closed, ResponseModel):
    """The requested unit or explicit dimensionless identity of every reduced value."""

    unit_id: UUID | None
    dimensionless: StrictBool = False

    @model_validator(mode="after")
    def _consistent_identity(self) -> SpecOutput:
        if (self.unit_id is None) != self.dimensionless:
            raise ValueError("A null output unit_id requires explicit dimensionless identity")
        return self


class RateParameters(Closed, ResponseModel):
    """The reviewed numeric input basis and natural-log or linear fit."""

    fit: Literal["linear", "log_linear"] = "linear"
    input_basis: SpecOutput


class RateCalculation(Closed):
    """Ordinary least squares with an intercept over native hours."""

    method: Literal["rate:v1"]
    parameters: RateParameters


Calculation = Annotated[
    ParameterlessCalculation | EventValueCalculation | RateCalculation,
    Field(discriminator="method"),
]


class ScientificSpecV1(Closed, ResponseModel):
    """The complete effective specification of one scalar response."""

    schema_version: Literal[1] = 1
    input: SpecInput
    selection: SpecSelection = Field(default_factory=SpecSelection)
    calculation: Calculation
    output: SpecOutput

    @field_validator("schema_version", mode="before")
    @classmethod
    def _integer_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema_version must be the integer 1")
        return value

    @model_validator(mode="after")
    def _event_window_pairs_with_event_value(self) -> ScientificSpecV1:
        if self.calculation.method == "rate:v1" and self.output.dimensionless:
            raise ValueError("rate:v1 requires a catalog result unit, including inverse hours")
        is_event_method = self.calculation.method == "event_value:v1"
        is_event_window = self.selection.window.kind == "event"
        if is_event_method and not is_event_window:
            raise ValueError("event_value:v1 needs a window of kind 'event'")
        if is_event_window and not is_event_method:
            raise ValueError("a window of kind 'event' is only for event_value:v1")
        return self


def evaluator_input_basis(spec: ScientificSpecV1) -> SpecOutput:
    """Return the observation conversion target independently of the result identity."""
    if isinstance(spec.calculation, RateCalculation):
        return spec.calculation.parameters.input_basis
    return spec.output


def dimensionless_pointer(spec: ScientificSpecV1) -> str | None:
    """Return the pointer, inside the spec, of a dimensionless identity, or None.

    No plan approval covers a dimensionless output or rate input basis, so a spec that
    declares one can never be calculated. Stored specs that declare one stay readable.
    """
    if spec.output.dimensionless:
        return "/output/dimensionless"
    if (
        isinstance(spec.calculation, RateCalculation)
        and spec.calculation.parameters.input_basis.dimensionless
    ):
        return "/calculation/parameters/input_basis/dimensionless"
    return None


BalanceWindow = Annotated[AllWindow | IntervalWindow | PhaseWindow, Field(discriminator="kind")]

_REQUIRED_ROLES: Mapping[BalanceMethodName, frozenset[BalanceRole]] = {
    "net_formation:v1": frozenset({"volume", "concentration"}),
    "yield:v1": frozenset({"volume", "formed_concentration", "consumed_concentration"}),
    "growth_rate_on_amounts:v1": frozenset({"volume", "concentration"}),
}
_OPTIONAL_ROLES: Mapping[BalanceMethodName, frozenset[BalanceRole]] = {
    "net_formation:v1": frozenset({"sampled_volume", "delivered"}),
    "yield:v1": frozenset({"sampled_volume", "formed_delivered", "consumed_delivered"}),
    "growth_rate_on_amounts:v1": frozenset({"sampled_volume"}),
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
}
SPECIES_ROLES: Mapping[BalanceRole, BalanceRole] = {
    "concentration": "delivered",
    "formed_concentration": "formed_delivered",
    "consumed_concentration": "consumed_delivered",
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


class ScientificSpecV2(Closed):
    """A quantity of an open reactor read from several inputs, one per role."""

    schema_version: Literal[2]
    inputs: dict[BalanceRole, SpecInput]
    selection: BalanceSelection = Field(default_factory=BalanceSelection)
    calculation: BalanceCalculation

    @field_validator("schema_version", mode="before")
    @classmethod
    def _integer_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema_version must be the integer 2")
        return value

    @model_validator(mode="after")
    def _roles_fit_the_method(self) -> ScientificSpecV2:
        method = self.calculation.method
        missing = sorted(_REQUIRED_ROLES[method] - self.inputs.keys())
        if missing:
            raise ValueError(f"{method} needs the roles {', '.join(missing)}")
        unread = sorted(self.inputs.keys() - _REQUIRED_ROLES[method] - _OPTIONAL_ROLES[method])
        if unread:
            raise ValueError(f"{method} does not read the roles {', '.join(unread)}")
        return self


class MetricIdentity(NamedTuple):
    """The catalogue facts a balance role is checked against."""

    quantity_kind: str | None
    species: str | None


def balance_role_problems(
    spec: ScientificSpecV2, identities: Mapping[UUID, MetricIdentity]
) -> dict[BalanceRole, str]:
    """Return why each role's metric does not fit the role; empty when every role fits.

    A role needs a metric of its quantity kind, a species' concentration and delivered
    metrics name one species, and a yield's formed and consumed species differ.

    Raises:
        KeyError: ``identities`` lacks a metric the spec names.
    """
    found = {role: identities[spec_input.metric_id] for role, spec_input in spec.inputs.items()}
    problems: dict[BalanceRole, str] = {
        role: (
            f"needs a {_ROLE_QUANTITY_KINDS[role]} metric, not "
            f"{identity.quantity_kind or 'an unclassified one'}"
        )
        for role, identity in found.items()
        if identity.quantity_kind != _ROLE_QUANTITY_KINDS[role]
    }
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
    return problems
