"""Closed, versioned selections and parameters for scientific scalar responses."""

from __future__ import annotations

from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import Field, StrictBool, StringConstraints, field_validator, model_validator

from app.core.quality import SelectableQuality
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed, FiniteNumber, ResponseModel
from app.schemas.run_facts import CatalogCode

ScalarMethodName = Literal[
    "min:v1", "max:v1", "sample_mean:v1", "last:v1", "event_value:v1", "rate:v1"
]
AmountMethodName = Literal[
    "net_formation:v1", "yield:v1", "growth_rate_on_amounts:v1", "viable_cell_integrals:v1"
]
ProductivityMethodName = Literal["volumetric_productivity:v1"]
SpecificRateMethodName = Literal["specific_rate:v1", "mean_specific_rate:v1"]
ClosureMethodName = Literal["closure:v1"]
MassClosureMethodName = Literal["mass_closure:v1"]
BalanceMethod = Literal[
    AmountMethodName,
    ProductivityMethodName,
    SpecificRateMethodName,
    ClosureMethodName,
    MassClosureMethodName,
]
MethodName = Literal[ScalarMethodName, BalanceMethod]
SourceKind = Literal["measurements", "assay_results"]
EventSelection = Literal["exact", "prior", "next", "nearest"]
TiterBasis = Literal["concentration", "cell_content", "mass_fraction", "active_titer"]
EventToleranceRule = Literal["event_value_tolerance_by_source:v1"]

WindowKind = Literal["all", "interval", "phase", "event", "event_span"]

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

    run_id: Annotated[UUID, NotAChoice("Identifies the run for the acquisition binding.")]
    acquisition_id: UUID


class RunPhaseBinding(_RunBinding):
    """The process phase whose closed interval is a run's window."""

    run_id: Annotated[UUID, NotAChoice("Identifies the run for the phase binding.")]
    phase_id: UUID


class RunEventBinding(_RunBinding):
    """The event instance a run's ``event_value`` is matched against."""

    run_id: Annotated[UUID, NotAChoice("Identifies the run for the event binding.")]
    event_id: UUID
    event_kind: CatalogCode | None = Field(default=None, exclude_if=lambda kind: kind is None)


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


class UniqueEventKind(Closed):
    """Take the single event of this catalog kind per run."""

    policy: Literal["unique_event_kind:v1"]
    event_kind: CatalogCode


class ExplicitEvents(Closed):
    """Take the event bound to each run."""

    policy: Literal["explicit_per_run:v1"]
    bindings: tuple[RunEventBinding, ...] = Field(min_length=1)

    _unique_runs = field_validator("bindings")(_unique_run_ids)


EventSelector = Annotated[UniqueEventKind | ExplicitEvents, Field(discriminator="policy")]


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


class EventSpanWindow(Closed):
    """The inclusive interval between the two selected events on a run."""

    kind: Literal["event_span"]
    start: EventSelector
    end: EventSelector


Window = Annotated[
    AllWindow | IntervalWindow | PhaseWindow | EventWindow | EventSpanWindow,
    Field(discriminator="kind"),
]


def event_selectors(window: Window) -> tuple[tuple[str, EventSelector], ...]:
    """Return the named selectors for every event a window reads."""
    if window.kind == "event":
        return (("event", window.event),)
    if window.kind == "event_span":
        return (("start", window.start), ("end", window.end))
    return ()


class TiterPartner(Closed):
    """The value and same-sample assay consumed by a titer conversion."""

    sample_id: UUID | None
    sample_code: str | None
    assay_result_id: UUID | None = None
    value: FiniteNumber | None = None
    ambiguous: bool = False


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


class ScalarSpecInput(SpecInput):
    """An observation input with an optional titer basis for scalar responses."""

    titer_basis: TiterBasis | None = Field(default=None, exclude_if=lambda value: value is None)
    density_kg_per_l: FiniteNumber | None = Field(
        default=None, gt=0, exclude_if=lambda value: value is None
    )

    @property
    def partner_code(self) -> str | None:
        if self.titer_basis == "cell_content":
            return "dry_cell_weight"
        if self.titer_basis == "mass_fraction" and self.density_kg_per_l is None:
            return "broth_density"
        return None

    @model_validator(mode="after")
    def _titer_basis_matches_source(self) -> ScalarSpecInput:
        if self.density_kg_per_l is not None and self.titer_basis != "mass_fraction":
            raise ValueError("constant density applies only to mass fraction")
        if self.partner_code is not None and self.source_kind != "assay_results":
            raise ValueError("same-sample titer conversion needs assay results")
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
    tolerance_rule: EventToleranceRule | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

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


class Operand(Closed):
    """A named summary copied by value, never a lookup of another result."""

    name: Annotated[Label, Field(max_length=100)]
    input: SpecInput
    window: Annotated[AllWindow | IntervalWindow, Field(discriminator="kind")]
    quality: tuple[SelectableQuality, ...]
    method: Literal["last:v1", "sample_mean:v1", "min:v1", "max:v1"]
    unit_id: UUID

    def specification(self) -> ScientificSpecV1:
        return ScientificSpecV1(
            input=ScalarSpecInput.model_validate(self.input.model_dump()),
            selection=SpecSelection(quality=self.quality, window=self.window),
            calculation=ParameterlessCalculation(method=self.method),
            output=SpecOutput(unit_id=self.unit_id),
        )


POINT_METHODS = frozenset(
    {"change:v1", "log_change:v1", "two_point_rate:v1", "two_point_log_rate:v1"}
)


OBSERVED_METHODS = frozenset(
    {"first_reach:v1", "episodes:v1", "duration:v1", "after_peak:v1", "area:v1", "viable_area:v1"}
)


class Formula(Closed):
    """A single operation with explicit observation units and no nesting."""

    operation: Literal[
        "sum:v1",
        "difference:v1",
        "ratio:v1",
        "scale:v1",
        "series_ratio:v1",
        "series_difference:v1",
        "linear:v1",
        "change:v1",
        "log_change:v1",
        "two_point_rate:v1",
        "two_point_log_rate:v1",
        "change_difference:v1",
        "first_reach:v1",
        "episodes:v1",
        "duration:v1",
        "after_peak:v1",
        "area:v1",
        "viable_area:v1",
    ]
    input_unit_id: UUID
    left_name: Annotated[Label, Field(max_length=100)]
    right: Operand | None = None
    threshold: FiniteNumber | None = Field(default=None, exclude_if=lambda v: v is None)
    comparison: Literal["above", "below", "at_least", "at_most"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    gap_hours: FiniteNumber | None = Field(default=None, gt=0, exclude_if=lambda v: v is None)
    intercept: FiniteNumber | None = Field(default=None, exclude_if=lambda v: v is None)
    factor: FiniteNumber | None = None
    factor_unit: Literal["1", "g/L per OD"] | None = None

    @model_validator(mode="after")
    def _operands(self) -> Formula:
        threshold = self.operation in {
            "first_reach:v1",
            "episodes:v1",
            "duration:v1",
            "viable_area:v1",
        }
        if threshold != (self.threshold is not None) or threshold != (self.comparison is not None):
            raise ValueError("Choose a threshold and a comparison for threshold methods only.")
        if (self.operation in {"duration:v1", "area:v1", "viable_area:v1"}) != (
            self.gap_hours is not None
        ):
            raise ValueError("Duration and integration need a maximum gap in hours.")
        if self.operation == "viable_area:v1":
            if self.threshold is None or not 0 <= self.threshold <= 100:
                raise ValueError("Choose a viability threshold from 0 to 100 percent.")
        elif self.operation in POINT_METHODS | OBSERVED_METHODS:
            if (
                self.right
                or self.factor is not None
                or self.factor_unit
                or self.intercept is not None
            ):
                raise ValueError("This calculation uses one measured series.")
            return self
        if (self.operation == "linear:v1") != (self.intercept is not None):
            raise ValueError("Enter an intercept for a linear conversion, including zero.")
        if self.operation in {"scale:v1", "linear:v1"}:
            if self.right or self.factor is None or not self.factor_unit:
                raise ValueError("Choose a factor and its unit.")
        elif self.right is None or self.factor is not None or self.factor_unit is not None:
            raise ValueError("Choose a second quantity.")
        else:
            self.right.specification()
        return self


@choice_bearing()
class ScientificSpecV1(Closed, ResponseModel):
    """The complete effective specification of one scalar response."""

    schema_version: Annotated[
        Literal[1], NotAChoice("Identifies the format of the specification.")
    ] = 1
    input: ScalarSpecInput
    selection: SpecSelection = Field(default_factory=SpecSelection)
    calculation: Calculation
    output: SpecOutput
    formula: Formula | None = Field(default=None, exclude_if=lambda v: v is None)

    @field_validator("schema_version", mode="before")
    @classmethod
    def _integer_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema_version must be the integer 1")
        return value

    @model_validator(mode="after")
    def _event_window_pairs_with_event_value(self) -> ScientificSpecV1:
        if self.calculation.method == "rate:v1" and (
            self.output.dimensionless or self.input.titer_basis is not None
        ):
            raise ValueError(
                "rate:v1 requires a catalog rate unit and its own reviewed input basis"
            )
        if self.formula and (
            not isinstance(self.calculation, ParameterlessCalculation)
            or self.input.titer_basis not in (None, "concentration")
            or self.output.dimensionless
        ):
            raise ValueError("Choose a summary of measured values with a catalog unit.")
        if self.formula and self.formula.operation == "viable_area:v1":
            if not self.formula.right or self.formula.right.window != self.selection.window:
                raise ValueError("Use the same time window for cell density and viability.")
        if self.formula and self.formula.operation == "change_difference:v1":
            right = self.formula.right
            if (
                not right
                or right.window.kind != "interval"
                or right.window.start_hours >= right.window.end_hours
            ):
                raise ValueError("Choose two reading times for the second change.")
        if self.formula and (
            self.formula.operation in POINT_METHODS
            or self.formula.operation == "change_difference:v1"
        ):
            window = self.selection.window
            if not isinstance(window, IntervalWindow) or window.start_hours >= window.end_hours:
                raise ValueError("Choose two distinct reading times in increasing order.")
        is_event_method = self.calculation.method == "event_value:v1"
        is_event_window = self.selection.window.kind == "event"
        if is_event_method and not is_event_window:
            raise ValueError("event_value:v1 needs a window of kind 'event'")
        if is_event_window and not is_event_method:
            raise ValueError("a window of kind 'event' is only for event_value:v1")
        return self


def evaluator_input_basis(spec: ScientificSpecV1) -> SpecOutput:
    """Return the observation conversion target independently of the result identity."""
    if spec.formula:
        return SpecOutput(unit_id=spec.formula.input_unit_id)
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
