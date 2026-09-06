"""Closed, versioned selections and parameters for scientific scalar responses."""

from __future__ import annotations

from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)

MethodName = Literal["min:v1", "max:v1", "sample_mean:v1", "last:v1", "event_value:v1"]
SourceKind = Literal["measurements", "assay_results"]
EventSelection = Literal["exact", "prior", "next", "nearest"]
SelectableQuality = Literal["good", "suspect"]
WindowKind = Literal["all", "interval", "phase", "event"]

FiniteFloat = Annotated[float, Field(allow_inf_nan=False, strict=True)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

# Responses default to good-only and may opt into suspect; ``bad`` never enters a new
# scientific summary, so it is not a selectable quality at all (launch decision D07).
_QUALITY_RANK = {quality: rank for rank, quality in enumerate(get_args(SelectableQuality))}


class _ClosedModel(BaseModel):
    """Base for every spec model: unknown fields fail and instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _unique_run_ids(cls: type, bindings: tuple[_RunBinding, ...]) -> tuple[_RunBinding, ...]:
    seen: set[UUID] = set()
    for binding in bindings:
        if binding.run_id in seen:
            raise ValueError(f"run {binding.run_id} is bound more than once")
        seen.add(binding.run_id)
    return bindings


class _RunBinding(_ClosedModel):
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


class UniqueEligibleAcquisition(_ClosedModel):
    """Take the single eligible acquisition per run; more than one is ambiguous."""

    policy: Literal["unique_eligible_acquisition:v1"] = "unique_eligible_acquisition:v1"


class ExplicitAcquisitions(_ClosedModel):
    """Take the acquisition bound to each run; an unbound run has no result."""

    policy: Literal["explicit_per_run:v1"]
    bindings: tuple[RunAcquisitionBinding, ...] = Field(min_length=1)

    _unique_runs = field_validator("bindings")(_unique_run_ids)


AcquisitionSelection = Annotated[
    UniqueEligibleAcquisition | ExplicitAcquisitions, Field(discriminator="policy")
]


class UniquePhaseType(_ClosedModel):
    """Take the single phase of this type per run; none or several is not a window."""

    policy: Literal["unique_phase_type:v1"]
    phase_type: Label


class ExplicitPhases(_ClosedModel):
    """Take the phase bound to each run."""

    policy: Literal["explicit_per_run:v1"]
    bindings: tuple[RunPhaseBinding, ...] = Field(min_length=1)

    _unique_runs = field_validator("bindings")(_unique_run_ids)


PhaseSelector = Annotated[UniquePhaseType | ExplicitPhases, Field(discriminator="policy")]


class UniqueEventType(_ClosedModel):
    """Take the single event of this type per run; none or several is not an instant."""

    policy: Literal["unique_event_type:v1"]
    event_type: Label


class ExplicitEvents(_ClosedModel):
    """Take the event bound to each run."""

    policy: Literal["explicit_per_run:v1"]
    bindings: tuple[RunEventBinding, ...] = Field(min_length=1)

    _unique_runs = field_validator("bindings")(_unique_run_ids)


EventSelector = Annotated[UniqueEventType | ExplicitEvents, Field(discriminator="policy")]


class AllWindow(_ClosedModel):
    """Every selected observation, timed or not."""

    kind: Literal["all"] = "all"


class IntervalWindow(_ClosedModel):
    """Observations whose native time lies in the closed interval, in source-relative hours."""

    kind: Literal["interval"]
    start_hours: FiniteFloat
    end_hours: FiniteFloat

    @model_validator(mode="after")
    def _ordered(self) -> IntervalWindow:
        if self.start_hours > self.end_hours:
            raise ValueError("start_hours must not exceed end_hours")
        return self


class PhaseWindow(_ClosedModel):
    """Observations inside one closed process phase, resolved per run."""

    kind: Literal["phase"]
    phase: PhaseSelector


class EventWindow(_ClosedModel):
    """The event instant an ``event_value`` is matched against, resolved per run."""

    kind: Literal["event"]
    event: EventSelector


Window = Annotated[
    AllWindow | IntervalWindow | PhaseWindow | EventWindow, Field(discriminator="kind")
]


class SpecInput(_ClosedModel):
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


class SpecSelection(_ClosedModel):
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


class EmptyParameters(_ClosedModel):
    """The parameter set of a method that takes none."""


class EventValueParameters(_ClosedModel):
    """How ``event_value:v1`` matches an observation to the event instant.

    ``exact`` has tolerance 0 and the other selections need a finite positive tolerance;
    the boundary is inclusive either way.
    """

    selection: EventSelection
    tolerance_hours: FiniteFloat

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


class ParameterlessCalculation(_ClosedModel):
    """One of the four methods that take no parameters."""

    method: Literal["min:v1", "max:v1", "sample_mean:v1", "last:v1"]
    parameters: EmptyParameters = Field(default_factory=EmptyParameters)


class EventValueCalculation(_ClosedModel):
    """``event_value:v1`` with its matching parameters."""

    method: Literal["event_value:v1"]
    parameters: EventValueParameters


Calculation = Annotated[
    ParameterlessCalculation | EventValueCalculation, Field(discriminator="method")
]


class SpecOutput(_ClosedModel):
    """The requested unit or explicit dimensionless identity of every reduced value."""

    unit_id: UUID | None
    dimensionless: StrictBool = False

    @model_validator(mode="after")
    def _consistent_identity(self) -> SpecOutput:
        if (self.unit_id is None) != self.dimensionless:
            raise ValueError("A null output unit_id requires explicit dimensionless identity")
        return self


class ScientificSpecV1(_ClosedModel):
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
        is_event_method = self.calculation.method == "event_value:v1"
        is_event_window = self.selection.window.kind == "event"
        if is_event_method and not is_event_window:
            raise ValueError("event_value:v1 needs a window of kind 'event'")
        if is_event_window and not is_event_method:
            raise ValueError("a window of kind 'event' is only for event_value:v1")
        return self
