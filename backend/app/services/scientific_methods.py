"""Evaluate the six scalar methods over resolved inputs without HTTP or database access.

The caller resolves acquisition, time frame and output-unit conversion before evaluation.
Unresolved context produces a non-value outcome. Reducers consume observations once and
retain bounded origin samples; ``rate:v1`` also keeps its included (time, value) pairs
(docs/contracts/scientific-specifications.md).
"""

from __future__ import annotations

import math
from array import array
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from typing import Literal, Protocol
from uuid import UUID

import numpy as np

from app.core.digests import sha256_hex
from app.core.quality import QUALITY_VALUES, MeasurementQuality, classify_reading
from app.schemas.scientific_specs import (
    AllWindow,
    EmptyParameters,
    EventSelection,
    EventValueParameters,
    ExplicitAcquisitions,
    ExplicitEvents,
    ExplicitPhases,
    IntervalWindow,
    MethodName,
    PhaseWindow,
    RateParameters,
    ScientificSpecV1,
    SourceKind,
    SpecInput,
    Window,
    evaluator_input_basis,
)

EVALUATOR_VERSION = 2
ORIGIN_SAMPLE_LIMIT = 8


def version_digest(component: str, version: int) -> str:
    """Return the stored identity of a hand-bumped implementation version.

    Job, pointer and manifest columns accept only 64 hex characters.
    """
    return sha256_hex(f"{component}:{version}".encode())


IMPLEMENTATION_DIGEST = version_digest("evaluator", EVALUATOR_VERSION)


def _require_number(value: object, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number, not {type(value).__name__}")


class Outcome(StrEnum):
    """What one evaluation produced; only ``VALUE`` carries a number."""

    VALUE = "value"
    MISSING = "missing"
    INCOMPATIBLE = "incompatible"
    AMBIGUOUS = "ambiguous"


class ReasonCode(StrEnum):
    """Closed stable codes explaining every non-value outcome."""

    INSUFFICIENT_RATE_OBSERVATIONS = "insufficient_rate_observations"
    DEGENERATE_RATE_TIME = "degenerate_rate_time"
    OUTPUT_UNIT_INCOMPATIBLE = "output_unit_incompatible"
    ACQUISITION_NONE_ELIGIBLE = "acquisition_none_eligible"
    ACQUISITION_AMBIGUOUS = "acquisition_ambiguous"
    ACQUISITION_BINDING_MISSING = "acquisition_binding_missing"
    PHASE_MISSING = "phase_missing"
    PHASE_REPEATED = "phase_repeated"
    PHASE_OPEN = "phase_open"
    PHASE_BINDING_MISSING = "phase_binding_missing"
    EVENT_MISSING = "event_missing"
    EVENT_REPEATED = "event_repeated"
    EVENT_UNTIMED = "event_untimed"
    EVENT_BINDING_MISSING = "event_binding_missing"
    NATIVE_TIME_FRAME_INCOMPATIBLE = "native_time_frame_incompatible"
    NO_ELIGIBLE_OBSERVATIONS = "no_eligible_observations"
    NO_CANDIDATE_WITHIN_TOLERANCE = "no_candidate_within_tolerance"
    NON_FINITE_VALUE = "non_finite_value"
    UNTIMED_OBSERVATION = "untimed_observation"
    TIED_WINNING_TIME = "tied_winning_time"
    TIED_WINNING_CANDIDATE = "tied_winning_candidate"


REASON_OUTCOME: Mapping[ReasonCode, Outcome] = {
    ReasonCode.INSUFFICIENT_RATE_OBSERVATIONS: Outcome.MISSING,
    ReasonCode.DEGENERATE_RATE_TIME: Outcome.INCOMPATIBLE,
    ReasonCode.OUTPUT_UNIT_INCOMPATIBLE: Outcome.INCOMPATIBLE,
    ReasonCode.ACQUISITION_NONE_ELIGIBLE: Outcome.MISSING,
    ReasonCode.ACQUISITION_AMBIGUOUS: Outcome.AMBIGUOUS,
    ReasonCode.ACQUISITION_BINDING_MISSING: Outcome.INCOMPATIBLE,
    ReasonCode.PHASE_MISSING: Outcome.MISSING,
    ReasonCode.PHASE_REPEATED: Outcome.AMBIGUOUS,
    ReasonCode.PHASE_OPEN: Outcome.INCOMPATIBLE,
    ReasonCode.PHASE_BINDING_MISSING: Outcome.INCOMPATIBLE,
    ReasonCode.EVENT_MISSING: Outcome.MISSING,
    ReasonCode.EVENT_REPEATED: Outcome.AMBIGUOUS,
    ReasonCode.EVENT_UNTIMED: Outcome.INCOMPATIBLE,
    ReasonCode.EVENT_BINDING_MISSING: Outcome.INCOMPATIBLE,
    ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE: Outcome.INCOMPATIBLE,
    ReasonCode.NO_ELIGIBLE_OBSERVATIONS: Outcome.MISSING,
    ReasonCode.NO_CANDIDATE_WITHIN_TOLERANCE: Outcome.MISSING,
    ReasonCode.NON_FINITE_VALUE: Outcome.INCOMPATIBLE,
    ReasonCode.UNTIMED_OBSERVATION: Outcome.INCOMPATIBLE,
    ReasonCode.TIED_WINNING_TIME: Outcome.AMBIGUOUS,
    ReasonCode.TIED_WINNING_CANDIDATE: Outcome.AMBIGUOUS,
}

UNIT_REASONS = frozenset({ReasonCode.OUTPUT_UNIT_INCOMPATIBLE})
ACQUISITION_REASONS = frozenset(
    {
        ReasonCode.ACQUISITION_NONE_ELIGIBLE,
        ReasonCode.ACQUISITION_AMBIGUOUS,
        ReasonCode.ACQUISITION_BINDING_MISSING,
    }
)
PHASE_REASONS = frozenset(
    {
        ReasonCode.PHASE_MISSING,
        ReasonCode.PHASE_REPEATED,
        ReasonCode.PHASE_OPEN,
        ReasonCode.PHASE_BINDING_MISSING,
        ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE,
    }
)
EVENT_REASONS = frozenset(
    {
        ReasonCode.EVENT_MISSING,
        ReasonCode.EVENT_REPEATED,
        ReasonCode.EVENT_UNTIMED,
        ReasonCode.EVENT_BINDING_MISSING,
        ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE,
    }
)


@dataclass(frozen=True, slots=True)
class Observation:
    """One full-resolution observation of the selected acquisition.

    ``value`` is already in the spec's output unit. ``None`` and NaN are the storage
    markers for a reading that is absent; an infinity is a reading that cannot be
    reduced. ``time_hours`` is the native selected time, or ``None`` for an untimed assay.
    """

    origin_id: str
    acquisition_id: UUID
    quality: MeasurementQuality
    value: float | None
    time_hours: float | None = None

    def __post_init__(self) -> None:
        """Reject invalid origins, quality labels and numeric inputs."""
        if not self.origin_id:
            raise ValueError("an observation needs a stable origin_id")
        if self.quality not in QUALITY_VALUES:
            raise ValueError(f"unknown observation quality {self.quality!r}")
        if self.value is not None:
            _require_number(self.value, "value")
        if self.time_hours is not None:
            _require_number(self.time_hours, "time_hours")
        if self.time_hours is not None and not math.isfinite(self.time_hours):
            raise ValueError("time_hours must be finite or None")


@dataclass(frozen=True, slots=True)
class Unresolved:
    """Context the caller could not resolve, with the closed reason why."""

    reason: ReasonCode


@dataclass(frozen=True, slots=True)
class ResolvedAcquisition:
    """The one acquisition whose observations this evaluation reads."""

    acquisition_id: UUID


@dataclass(frozen=True, slots=True)
class ResolvedInterval:
    """A closed phase interval in the run's native hours."""

    phase_id: UUID
    start_hours: float
    end_hours: float

    def __post_init__(self) -> None:
        """Reject nonnumeric, non-finite or reversed phase bounds."""
        _require_number(self.start_hours, "start_hours")
        _require_number(self.end_hours, "end_hours")
        if not (math.isfinite(self.start_hours) and math.isfinite(self.end_hours)):
            raise ValueError("a resolved interval has finite bounds")
        if self.start_hours > self.end_hours:
            raise ValueError("a resolved interval has start_hours <= end_hours")


@dataclass(frozen=True, slots=True)
class ResolvedEventInstant:
    """The one event instance an ``event_value`` is matched against."""

    event_id: UUID
    time_hours: float

    def __post_init__(self) -> None:
        """Require a numeric, finite event coordinate."""
        _require_number(self.time_hours, "time_hours")
        if not math.isfinite(self.time_hours):
            raise ValueError("a resolved event instant has a finite time_hours")


@dataclass(frozen=True, slots=True)
class RunEvaluationInput:
    """Everything one run contributes to an evaluation, already resolved.

    ``values_unit_id`` and ``values_dimensionless`` must match the spec's output
    identity. A conversion the caller could not perform arrives as ``Unresolved``.
    ``window_instance`` is the resolved phase interval or event instant for a phase or
    event window and ``None`` for ``all`` and ``interval`` windows.
    """

    run_id: UUID
    acquisition: ResolvedAcquisition | Unresolved
    values_unit_id: UUID | None | Unresolved
    observations: Iterable[Observation]
    window_instance: ResolvedInterval | ResolvedEventInstant | Unresolved | None = None
    values_dimensionless: bool = False

    def __post_init__(self) -> None:
        """Require a consistent unit identity without inferring dimensionless values."""
        if type(self.values_dimensionless) is not bool:
            raise ValueError("values_dimensionless must be a boolean")
        if (self.values_unit_id is None) != self.values_dimensionless:
            raise ValueError("A null values_unit_id requires explicit dimensionless identity")


@dataclass(frozen=True, slots=True)
class ObservationAccounting:
    """Where every consumed observation went; each lands in exactly one bucket.

    Buckets are assigned in field order: quality first, then an absent value, then time
    and window, then finiteness. ``untimed`` holds observations without a native time
    that a time-bounded window could not place, or that ``last:v1`` needed a time for.
    """

    quality_excluded: int = 0
    missing_value: int = 0
    untimed: int = 0
    outside_window: int = 0
    non_finite: int = 0
    included: int = 0

    @property
    def total(self) -> int:
        """Number of observations consumed."""
        return (
            self.quality_excluded
            + self.missing_value
            + self.untimed
            + self.outside_window
            + self.non_finite
            + self.included
        )


@dataclass(frozen=True, slots=True)
class RateObservationAccounting(ObservationAccounting):
    """Rate accounting additionally separates nonpositive log observations."""

    nonpositive: int = 0

    @property
    def total(self) -> int:
        """Number of consumed observations, including nonpositive log exclusions."""
        return super(RateObservationAccounting, self).total + self.nonpositive


@dataclass(frozen=True, slots=True)
class RateFitEvidence:
    """Fit cardinality, determination, slope uncertainty and actual included native-hour bounds.

    ``standard_error`` covers only the scatter of the observations about the fit and is
    withheld, with ``standard_error_reason``, when the residuals are serially correlated.
    """

    n: int = 0
    r_squared: float | None = None
    r_squared_reason: Literal["constant_response", "fit_unavailable"] | None = "fit_unavailable"
    actual_start_hours: float | None = None
    actual_end_hours: float | None = None
    standard_error: float | None = None
    degrees_of_freedom: int | None = None
    residual_autocorrelation: float | None = None
    standard_error_reason: Literal["autocorrelated_residuals", "fit_unavailable"] | None = (
        "fit_unavailable"
    )


@dataclass(frozen=True, slots=True)
class ScalarResult:
    """The outcome of one method on one run, with bounded provenance.

    ``origin_ids`` is a sample of at most ``ORIGIN_SAMPLE_LIMIT`` origins behind the
    winning value or tie, in consumption order, and ``tie_count`` the full number of
    them. ``time_hours`` is the winning native time for ``last:v1`` and
    ``event_value:v1``; ``event_time_hours`` and ``distance_hours`` are set for
    ``event_value:v1`` only.
    """

    run_id: UUID
    method: MethodName
    outcome: Outcome
    accounting: ObservationAccounting
    value: float | None = None
    reason: ReasonCode | None = None
    origin_ids: tuple[str, ...] = ()
    tie_count: int | None = None
    time_hours: float | None = None
    event_time_hours: float | None = None
    distance_hours: float | None = None
    evaluator_version: int = EVALUATOR_VERSION
    implementation_digest: str = IMPLEMENTATION_DIGEST


@dataclass(frozen=True, slots=True)
class RateScalarResult(ScalarResult):
    """A rate outcome with fit evidence, leaving historical scalar fields unchanged."""

    fit: RateFitEvidence = RateFitEvidence()


@dataclass(frozen=True, slots=True)
class _Reduced:
    outcome: Outcome
    value: float | None = None
    reason: ReasonCode | None = None
    origin_ids: tuple[str, ...] = ()
    tie_count: int | None = None
    time_hours: float | None = None
    event_time_hours: float | None = None
    distance_hours: float | None = None
    fit: RateFitEvidence | None = None


class _Best:
    """Streaming arg-min over a comparable key, counting and sampling the ties."""

    def __init__(self) -> None:
        self.key: Fraction | float | int = 0
        self.observation: Observation | None = None
        self.tie_count = 0
        self.origin_ids: list[str] = []

    def offer(self, key: Fraction | float | int, observation: Observation) -> None:
        if self.observation is None or key < self.key:
            self.key = key
            self.observation = observation
            self.tie_count = 1
            self.origin_ids = [observation.origin_id]
        elif key == self.key:
            self.tie_count += 1
            if len(self.origin_ids) < ORIGIN_SAMPLE_LIMIT:
                self.origin_ids.append(observation.origin_id)

    def winner(self) -> Observation:
        assert self.observation is not None, "finish is only reached with an included observation"
        return self.observation


class _Reducer(Protocol):
    def observe(self, observation: Observation) -> None: ...

    def finish(self) -> _Reduced: ...


class _Extremum:
    def __init__(self, sign: int) -> None:
        self.sign = sign
        self.best = _Best()

    def observe(self, observation: Observation) -> None:
        self.best.offer(self.sign * observation.value, observation)

    def finish(self) -> _Reduced:
        return _Reduced(
            Outcome.VALUE,
            value=self.best.winner().value,
            origin_ids=tuple(self.best.origin_ids),
            tie_count=self.best.tie_count,
        )


class _SampleMean:
    # Exact rational accumulation, then one rounding: a running float sum would round on
    # every step and the mean would depend on consumption order.
    def __init__(self) -> None:
        self.total = Fraction(0)
        self.count = 0

    def observe(self, observation: Observation) -> None:
        self.total += Fraction(observation.value)
        self.count += 1

    def finish(self) -> _Reduced:
        return _Reduced(Outcome.VALUE, value=float(self.total / self.count))


def _sqrt(value: Fraction) -> float:
    shift = max(0, 129 - (value.numerator.bit_length() - value.denominator.bit_length()) // 2)
    root = math.isqrt((value.numerator << 2 * shift) // value.denominator)
    return float(Fraction(root, 1 << shift))


class RateFit:
    """Exact one-pass least squares of value, or its natural log, on native hours."""

    # The pairs are kept because the residual autocorrelation needs time order and
    # observations arrive in origin order.
    def __init__(self, logarithmic: bool) -> None:
        self.logarithmic = logarithmic
        self.n = 0
        self.sx = self.sy = self.sxx = self.sxy = self.syy = Fraction(0)
        self.start: float | None = None
        self.end: float | None = None
        self.times = array("d")
        self.values = array("d")
        self.time_ordered = True
        self.time_scale = self.value_scale = 1

    def observe(self, observation: Observation) -> None:
        """Add one timed observation to the sums."""
        time, value = observation.time_hours, observation.value
        assert time is not None and value is not None, "only timed values are included"
        self.add(float(time), math.log(value) if self.logarithmic else float(value))

    def add(self, time: float, value: float) -> None:
        """Add one point, already transformed, to the sums."""
        x = Fraction(time)
        y = Fraction(value)
        if self.times and (time, value) < (self.times[-1], self.values[-1]):
            self.time_ordered = False
        self.times.append(time)
        self.values.append(value)
        self.time_scale = max(self.time_scale, x.denominator)
        self.value_scale = max(self.value_scale, y.denominator)
        self.n += 1
        self.sx += x
        self.sy += y
        self.sxx += x * x
        self.sxy += x * y
        self.syy += y * y
        self.start = time if self.start is None else min(self.start, time)
        self.end = time if self.end is None else max(self.end, time)

    def unavailable(self) -> RateFitEvidence:
        """Return the evidence of a fit that gave no slope."""
        return RateFitEvidence(n=self.n, actual_start_hours=self.start, actual_end_hours=self.end)

    def _residual_autocorrelation(self) -> Fraction:
        n, p, q = self.n, self.time_scale, self.value_scale
        sx, sy = int(self.sx * p), int(self.sy * q)
        a = int((n * self.sxx - self.sx * self.sx) * p * p)
        b = int((n * self.sxy - self.sx * self.sy) * p * q)
        order = (
            range(n)
            if self.time_ordered
            else np.lexsort((np.frombuffer(self.values), np.frombuffer(self.times)))
        )
        lagged = squares = previous = 0
        for index in order:
            x, x_scale = self.times[index].as_integer_ratio()
            y, y_scale = self.values[index].as_integer_ratio()
            residual = a * (n * y * (q // y_scale) - sy) - b * (n * x * (p // x_scale) - sx)
            lagged += previous * residual
            squares += residual * residual
            previous = residual
        return Fraction(lagged, squares)

    def finish(self) -> _Reduced:
        """Return the slope with its evidence, or why there is none."""
        n = self.n
        xx = self.sxx - self.sx * self.sx / n
        xy = self.sxy - self.sx * self.sy / n
        yy = self.syy - self.sy * self.sy / n
        if xx == 0:
            return _Reduced(
                Outcome.INCOMPATIBLE, reason=ReasonCode.DEGENERATE_RATE_TIME, fit=self.unavailable()
            )
        residual_squares = yy - xy * xy / xx
        try:
            slope = float(xy / xx)
            standard_error = _sqrt(residual_squares / (n - 2) / xx)
        except OverflowError:
            return _Reduced(
                Outcome.INCOMPATIBLE, reason=ReasonCode.NON_FINITE_VALUE, fit=self.unavailable()
            )
        autocorrelation = self._residual_autocorrelation() if residual_squares else None
        withheld = (
            autocorrelation is not None
            and autocorrelation > 0
            and n * autocorrelation * autocorrelation > 4
        )
        r_squared = float(xy * xy / (xx * yy)) if yy else None
        return _Reduced(
            Outcome.VALUE,
            value=slope,
            fit=RateFitEvidence(
                n=n,
                r_squared=r_squared,
                r_squared_reason=None if yy else "constant_response",
                actual_start_hours=self.start,
                actual_end_hours=self.end,
                standard_error=None if withheld else standard_error,
                degrees_of_freedom=n - 2,
                residual_autocorrelation=None
                if autocorrelation is None
                else float(autocorrelation),
                standard_error_reason="autocorrelated_residuals" if withheld else None,
            ),
        )


class _Last:
    def __init__(self) -> None:
        self.best = _Best()

    def observe(self, observation: Observation) -> None:
        self.best.offer(-observation.time_hours, observation)

    def finish(self) -> _Reduced:
        winner = self.best.winner()
        return _Reduced(
            Outcome.VALUE,
            value=winner.value,
            origin_ids=tuple(self.best.origin_ids),
            tie_count=self.best.tie_count,
            time_hours=winner.time_hours,
        )


class _EventValue:
    def __init__(self, selection: EventSelection, event_time_hours: float) -> None:
        self.selection = selection
        self.event_time_hours = event_time_hours
        self.event_time = Fraction(event_time_hours)
        self.best = _Best()

    def observe(self, observation: Observation) -> None:
        time = Fraction(observation.time_hours)
        match self.selection:
            case "exact":
                key: Fraction | int = 0
            case "prior":
                key = -time
            case "next":
                key = time
            case "nearest":
                key = abs(time - self.event_time)
        self.best.offer(key, observation)

    def finish(self) -> _Reduced:
        winner = self.best.winner()
        return _Reduced(
            Outcome.VALUE,
            value=winner.value,
            origin_ids=tuple(self.best.origin_ids),
            tie_count=self.best.tie_count,
            time_hours=winner.time_hours,
            event_time_hours=self.event_time_hours,
            distance_hours=float(abs(Fraction(winner.time_hours) - self.event_time)),
        )


def _output_unit_reason(spec: ScientificSpecV1, run_input: RunEvaluationInput) -> ReasonCode | None:
    if isinstance(run_input.values_unit_id, Unresolved):
        return _slot_reason(run_input.values_unit_id, UNIT_REASONS, "values_unit_id")
    basis = evaluator_input_basis(spec)
    if (run_input.values_unit_id, run_input.values_dimensionless) != (
        basis.unit_id,
        basis.dimensionless,
    ):
        raise ValueError("Input values must match the spec's output unit identity")
    return None


@dataclass(frozen=True, slots=True)
class MethodDefinition:
    """A method's executable policies, parameter schema and replay identity.

    ``parameter_schema`` validates and normalizes effective parameters, including exact
    event tolerance. ``fixture_nodes`` are runnable pytest references. The implementation
    digest is the evaluator's version digest, not a deployment or catalogue identity.
    """

    name: MethodName
    version: int
    requires_native_time: bool
    empty_reason: ReasonCode
    reducer: Callable[[ScientificSpecV1, ResolvedEventInstant | None], _Reducer]
    parameter_schema: type[EmptyParameters] | type[EventValueParameters] | type[RateParameters]
    fixture_nodes: tuple[str, ...]
    tie_reason: ReasonCode | None = None
    allowed_source_kinds: tuple[SourceKind, ...] = ("measurements", "assay_results")
    minimum_observations: int = 1
    output_unit_rule: Callable[[ScientificSpecV1, RunEvaluationInput], ReasonCode | None] = (
        _output_unit_reason
    )
    implementation_digest: str = IMPLEMENTATION_DIGEST


def _rate_reducer(spec: ScientificSpecV1, event: ResolvedEventInstant | None) -> _Reducer:
    parameters = spec.calculation.parameters
    assert isinstance(parameters, RateParameters), "rate:v1 takes rate parameters"
    return RateFit(parameters.fit == "log_linear")


def _event_reducer(spec: ScientificSpecV1, event: ResolvedEventInstant | None) -> _Reducer:
    assert event is not None, "event_value:v1 is only reduced with a resolved event instant"
    return _EventValue(spec.calculation.parameters.selection, event.time_hours)


METHOD_REGISTRY: Mapping[MethodName, MethodDefinition] = {
    "rate:v1": MethodDefinition(
        name="rate:v1",
        version=1,
        requires_native_time=True,
        empty_reason=ReasonCode.INSUFFICIENT_RATE_OBSERVATIONS,
        reducer=_rate_reducer,
        parameter_schema=RateParameters,
        minimum_observations=3,
        fixture_nodes=("tests/test_scientific_methods.py::test_rate_independent_goldens",),
    ),
    "min:v1": MethodDefinition(
        name="min:v1",
        version=1,
        requires_native_time=False,
        empty_reason=ReasonCode.NO_ELIGIBLE_OBSERVATIONS,
        reducer=lambda spec, event: _Extremum(1),
        parameter_schema=EmptyParameters,
        fixture_nodes=(
            "tests/test_scientific_methods.py::test_extrema_pick_the_extremum_and_name_its_origin",
        ),
    ),
    "max:v1": MethodDefinition(
        name="max:v1",
        version=1,
        requires_native_time=False,
        empty_reason=ReasonCode.NO_ELIGIBLE_OBSERVATIONS,
        reducer=lambda spec, event: _Extremum(-1),
        parameter_schema=EmptyParameters,
        fixture_nodes=(
            "tests/test_scientific_methods.py::test_extrema_pick_the_extremum_and_name_its_origin",
        ),
    ),
    "sample_mean:v1": MethodDefinition(
        name="sample_mean:v1",
        version=1,
        requires_native_time=False,
        empty_reason=ReasonCode.NO_ELIGIBLE_OBSERVATIONS,
        reducer=lambda spec, event: _SampleMean(),
        parameter_schema=EmptyParameters,
        fixture_nodes=(
            (
                "tests/test_scientific_methods.py::"
                "test_gf07_sample_mean_is_the_observation_mean_not_time_weighted"
            ),
        ),
    ),
    "last:v1": MethodDefinition(
        name="last:v1",
        version=1,
        requires_native_time=True,
        empty_reason=ReasonCode.NO_ELIGIBLE_OBSERVATIONS,
        reducer=lambda spec, event: _Last(),
        parameter_schema=EmptyParameters,
        fixture_nodes=("tests/test_scientific_methods.py::test_last_takes_the_latest_native_time",),
        tie_reason=ReasonCode.TIED_WINNING_TIME,
    ),
    "event_value:v1": MethodDefinition(
        name="event_value:v1",
        version=1,
        requires_native_time=True,
        empty_reason=ReasonCode.NO_CANDIDATE_WITHIN_TOLERANCE,
        reducer=_event_reducer,
        parameter_schema=EventValueParameters,
        fixture_nodes=(
            "tests/test_scientific_methods.py::test_nearest_within_tolerance_or_missing",
        ),
        tie_reason=ReasonCode.TIED_WINNING_CANDIDATE,
    ),
}


def _slot_reason(unresolved: Unresolved, allowed: frozenset[ReasonCode], slot: str) -> ReasonCode:
    if unresolved.reason not in allowed:
        raise ValueError(f"{unresolved.reason} is not a reason for {slot}")
    return unresolved.reason


def _context_reason(
    spec: ScientificSpecV1, run_input: RunEvaluationInput, definition: MethodDefinition
) -> ReasonCode | None:
    """The first unresolved piece of context, checking unit, acquisition, then window."""
    if spec.input.source_kind not in definition.allowed_source_kinds:
        raise ValueError(f"{definition.name} does not accept {spec.input.source_kind}")
    unit_reason = definition.output_unit_rule(spec, run_input)
    if unit_reason is not None:
        return unit_reason
    return input_context_reason(spec.input, spec.selection.window, run_input)


def input_context_reason(
    spec_input: SpecInput, window: Window, run_input: RunEvaluationInput
) -> ReasonCode | None:
    """Return the first unresolved acquisition or window context of one input."""
    acquisition_selection = spec_input.acquisition_selection
    if isinstance(acquisition_selection, ExplicitAcquisitions):
        binding = next(
            (item for item in acquisition_selection.bindings if item.run_id == run_input.run_id),
            None,
        )
        if binding is None:
            return ReasonCode.ACQUISITION_BINDING_MISSING
        if (
            isinstance(run_input.acquisition, ResolvedAcquisition)
            and run_input.acquisition.acquisition_id != binding.acquisition_id
        ):
            raise ValueError("resolved acquisition contradicts the explicit binding")
    if isinstance(run_input.acquisition, Unresolved):
        return _slot_reason(run_input.acquisition, ACQUISITION_REASONS, "acquisition")

    window_kind = window.kind
    instance = run_input.window_instance
    if isinstance(window, (AllWindow, IntervalWindow)):
        if instance is not None:
            raise ValueError(f"a window of kind {window_kind!r} takes no window_instance")
        return None
    selector = window.phase if isinstance(window, PhaseWindow) else window.event
    binding = None
    if isinstance(selector, (ExplicitPhases, ExplicitEvents)):
        binding = next(
            (item for item in selector.bindings if item.run_id == run_input.run_id), None
        )
        if binding is None:
            return (
                ReasonCode.PHASE_BINDING_MISSING
                if window_kind == "phase"
                else ReasonCode.EVENT_BINDING_MISSING
            )
    if isinstance(instance, Unresolved):
        allowed = PHASE_REASONS if window_kind == "phase" else EVENT_REASONS
        return _slot_reason(instance, allowed, "window_instance")
    expected = ResolvedInterval if window_kind == "phase" else ResolvedEventInstant
    if not isinstance(instance, expected):
        raise ValueError(f"a window of kind {window_kind!r} needs a {expected.__name__}")
    if binding is not None:
        if isinstance(instance, ResolvedInterval) and instance.phase_id != binding.phase_id:
            raise ValueError("resolved phase contradicts the explicit binding")
        if isinstance(instance, ResolvedEventInstant) and instance.event_id != binding.event_id:
            raise ValueError("resolved event contradicts the explicit binding")
    return None


def _window_bounds(
    spec: ScientificSpecV1, instance: ResolvedInterval | ResolvedEventInstant | None
) -> tuple[Fraction, Fraction] | None:
    """Closed bounds a candidate's native time must lie in, or None for ``all``.

    Bounds are exact rationals of the given binary64 values, so an inclusive boundary is
    decided by the numbers themselves and not by a rounded subtraction.
    """
    window = spec.selection.window
    if window.kind == "all":
        return None
    if window.kind == "interval":
        return Fraction(window.start_hours), Fraction(window.end_hours)
    if isinstance(instance, ResolvedInterval):
        return Fraction(instance.start_hours), Fraction(instance.end_hours)
    assert isinstance(instance, ResolvedEventInstant), "checked by _context_reason"
    event = Fraction(instance.time_hours)
    parameters = spec.calculation.parameters
    tolerance = Fraction(parameters.tolerance_hours)
    match parameters.selection:
        case "exact":
            return event, event
        case "prior":
            return event - tolerance, event
        case "next":
            return event, event + tolerance
    return event - tolerance, event + tolerance


def evaluate(spec: ScientificSpecV1, run_input: RunEvaluationInput) -> ScalarResult:
    """Reduce one run's observations under the spec's method.

    Raises:
        ValueError: the input contradicts the spec or itself, which is a caller defect
            rather than a scientific outcome: an observation from another acquisition,
            values declared in a unit other than the spec's output unit, a window
            instance that does not fit the window kind, or a reason in the wrong slot.
    """
    definition = METHOD_REGISTRY[spec.calculation.method]
    is_rate = spec.calculation.method == "rate:v1"
    reason = _context_reason(spec, run_input, definition)
    if reason is not None:
        return _non_value(
            spec,
            run_input,
            reason,
            RateObservationAccounting() if is_rate else ObservationAccounting(),
        )

    acquisition_id = run_input.acquisition.acquisition_id
    instance = run_input.window_instance
    bounds = _window_bounds(spec, instance)
    allowed_quality = set(spec.selection.quality)
    time_required = bounds is not None or definition.requires_native_time
    reducer = definition.reducer(
        spec, instance if isinstance(instance, ResolvedEventInstant) else None
    )
    counts = dict.fromkeys(ObservationAccounting.__dataclass_fields__, 0)
    if is_rate:
        counts["nonpositive"] = 0

    for observation in run_input.observations:
        if observation.acquisition_id != acquisition_id:
            raise ValueError(
                f"observation {observation.origin_id} belongs to acquisition "
                f"{observation.acquisition_id}, not the resolved {acquisition_id}"
            )
        value, time = observation.value, observation.time_hours
        if observation.quality not in allowed_quality:
            counts["quality_excluded"] += 1
        elif classify_reading(value) == "missing":
            counts["missing_value"] += 1
        elif time is None and time_required:
            counts["untimed"] += 1
        elif bounds is not None and not (bounds[0] <= Fraction(time) <= bounds[1]):
            counts["outside_window"] += 1
        elif math.isinf(value):
            counts["non_finite"] += 1
        elif is_rate and spec.calculation.parameters.fit == "log_linear" and value <= 0:
            counts["nonpositive"] += 1
        else:
            counts["included"] += 1
            reducer.observe(observation)

    accounting = (RateObservationAccounting if is_rate else ObservationAccounting)(**counts)
    fit = reducer.unavailable() if isinstance(reducer, RateFit) else None
    if accounting.non_finite:
        return _non_value(spec, run_input, ReasonCode.NON_FINITE_VALUE, accounting, fit)
    if accounting.untimed and bounds is None and not is_rate:
        return _non_value(spec, run_input, ReasonCode.UNTIMED_OBSERVATION, accounting)
    if accounting.included < definition.minimum_observations:
        return _non_value(spec, run_input, definition.empty_reason, accounting, fit)

    reduced = reducer.finish()
    tie_reason = definition.tie_reason if (reduced.tie_count or 0) > 1 else None
    return (RateScalarResult if is_rate else ScalarResult)(
        run_id=run_input.run_id,
        method=spec.calculation.method,
        outcome=Outcome.AMBIGUOUS if tie_reason is not None else reduced.outcome,
        accounting=accounting,
        value=None if tie_reason is not None else reduced.value,
        reason=tie_reason or reduced.reason,
        origin_ids=reduced.origin_ids,
        tie_count=reduced.tie_count,
        time_hours=reduced.time_hours,
        event_time_hours=reduced.event_time_hours,
        distance_hours=reduced.distance_hours,
        implementation_digest=definition.implementation_digest,
        **({"fit": reduced.fit} if is_rate else {}),
    )


def _non_value(
    spec: ScientificSpecV1,
    run_input: RunEvaluationInput,
    reason: ReasonCode,
    accounting: ObservationAccounting,
    fit: RateFitEvidence | None = None,
) -> ScalarResult:
    is_rate = spec.calculation.method == "rate:v1"
    return (RateScalarResult if is_rate else ScalarResult)(
        run_id=run_input.run_id,
        method=spec.calculation.method,
        outcome=REASON_OUTCOME[reason],
        accounting=accounting,
        reason=reason,
        **({"fit": fit or RateFitEvidence()} if is_rate else {}),
    )
