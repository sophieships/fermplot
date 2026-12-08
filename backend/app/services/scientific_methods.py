"""Evaluate the scalar methods on resolved inputs (docs/contracts/scientific-specifications.md)."""

from __future__ import annotations

import math
from array import array
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal, Protocol, TypedDict
from uuid import UUID

import numpy as np

from app.core.assay_rows import Censoring
from app.core.digests import sha256_hex
from app.core.elapsed import exact_time_distance
from app.core.quality import QUALITY_VALUES, MeasurementQuality, classify_reading
from app.schemas.scientific_specs import (
    EmptyParameters,
    EventValueParameters,
    ExplicitAcquisitions,
    ExplicitEvents,
    ExplicitPhases,
    RateParameters,
    RunPhaseBinding,
    ScalarMethodName,
    ScientificSpecV1,
    SourceKind,
    SpecInput,
    TiterBasis,
    TiterPartner,
    Window,
    evaluator_input_basis,
)
from app.services.scientific_outcomes import (
    ACQUISITION_REASONS,
    EVENT_REASONS,
    PHASE_REASONS,
    UNIT_REASONS,
)
from app.services.scientific_outcomes import (
    REASON_OUTCOME as REASON_OUTCOME,
)
from app.services.scientific_outcomes import (
    Outcome as Outcome,
)
from app.services.scientific_outcomes import (
    ReasonCode as ReasonCode,
)

EVALUATOR_VERSION = 3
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


@dataclass(frozen=True, slots=True)
class Observation:
    """One full-resolution observation of the selected acquisition.

    ``value`` is already in the spec's output unit. ``None`` and NaN are the storage
    markers for a reading that is absent; an infinity is a reading that cannot be
    reduced. ``time_hours`` is the native selected time, or ``None`` for an untimed assay.
    ``censoring`` marks a reporting limit in ``value``.
    """

    origin_id: str
    acquisition_id: UUID
    quality: MeasurementQuality
    value: float | None
    time_hours: float | None = None
    titer_partner: TiterPartner | None = None
    censoring: Censoring | None = None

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
    """A closed interval from a phase or two events in the run's native hours."""

    phase_id: UUID | None
    start_hours: float
    end_hours: float
    event_ids: tuple[UUID, UUID] | None = None

    def __post_init__(self) -> None:
        """Reject nonnumeric, non-finite or reversed bounds."""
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
    method: ScalarMethodName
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
    titer_basis: TiterBasis | None = None
    titer_partners: tuple[TiterPartner, ...] | None = None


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
    titer_partners: tuple[TiterPartner, ...] | None = None


class _Best:
    """Streaming arg-min over a comparable key, counting and sampling the ties."""

    def __init__(self) -> None:
        self.key: Fraction | float | int = 0
        self.observation: Observation | None = None
        self.tie_count = 0
        self.origin_ids: list[str] = []
        self.partners: list[TiterPartner] = []

    def offer(self, key: Fraction | float | int, observation: Observation) -> None:
        if self.observation is None or key < self.key:
            self.key = key
            self.observation = observation
            self.tie_count = 1
            self.origin_ids = [observation.origin_id]
            self.partners = [observation.titer_partner] if observation.titer_partner else []
        elif key == self.key:
            self.tie_count += 1
            if len(self.origin_ids) < ORIGIN_SAMPLE_LIMIT:
                self.origin_ids.append(observation.origin_id)
                if observation.titer_partner:
                    self.partners.append(observation.titer_partner)

    def winner(self) -> Observation:
        assert self.observation is not None, "finish is only reached with an included observation"
        return self.observation


class _Reducer(Protocol):
    def observe(self, observation: Observation, value: float, time: float, /) -> None: ...

    def finish(self) -> _Reduced: ...


class _Extremum:
    def __init__(self, sign: int) -> None:
        self.sign = sign
        self.best = _Best()

    def observe(self, observation: Observation, value: float, _time: float | None = None) -> None:
        self.best.offer(self.sign * value, observation)

    def finish(self) -> _Reduced:
        return _Reduced(
            Outcome.VALUE,
            value=self.best.winner().value,
            origin_ids=tuple(self.best.origin_ids),
            tie_count=self.best.tie_count,
            titer_partners=tuple(self.best.partners) or None,
        )


class _SampleMean:
    # Exact rational accumulation, then one rounding: a running float sum would round on
    # every step and the mean would depend on consumption order.
    def __init__(self) -> None:
        self.total = Fraction(0)
        self.count = 0
        self.partners: list[TiterPartner] = []

    def observe(self, observation: Observation, value: float, _time: float | None = None) -> None:
        if observation.titer_partner and len(self.partners) < ORIGIN_SAMPLE_LIMIT:
            self.partners.append(observation.titer_partner)
        self.total += Fraction(value)
        self.count += 1

    def finish(self) -> _Reduced:
        return _Reduced(
            Outcome.VALUE,
            value=float(self.total / self.count),
            titer_partners=tuple(self.partners) or None,
        )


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

    def observe(self, _observation: Observation, value: float, time: float) -> None:
        """Add one timed observation to the sums."""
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

    def observe(self, observation: Observation, _value: float, time: float) -> None:
        self.best.offer(-time, observation)

    def finish(self) -> _Reduced:
        winner = self.best.winner()
        return _Reduced(
            Outcome.VALUE,
            value=winner.value,
            origin_ids=tuple(self.best.origin_ids),
            tie_count=self.best.tie_count,
            titer_partners=tuple(self.best.partners) or None,
            time_hours=winner.time_hours,
        )


class _EventValue:
    def __init__(self, event_time_hours: float) -> None:
        self.event_time_hours = event_time_hours
        self.event_time = Fraction(event_time_hours)
        self.best = _Best()

    def observe(self, observation: Observation, _value: float, time: float) -> None:
        self.best.offer(exact_time_distance(time, self.event_time), observation)

    def finish(self) -> _Reduced:
        winner = self.best.winner()
        return _Reduced(
            Outcome.VALUE,
            value=winner.value,
            origin_ids=tuple(self.best.origin_ids),
            tie_count=self.best.tie_count,
            titer_partners=tuple(self.best.partners) or None,
            time_hours=winner.time_hours,
            event_time_hours=self.event_time_hours,
            distance_hours=float(self.best.key),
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

    name: ScalarMethodName
    version: int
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
    if spec.calculation.method != "event_value:v1" or event is None:
        raise ValueError("event_value:v1 requires event parameters and a resolved instant")
    return _EventValue(event.time_hours)


METHOD_REGISTRY: Mapping[ScalarMethodName, MethodDefinition] = {
    "rate:v1": MethodDefinition(
        name="rate:v1",
        version=1,
        empty_reason=ReasonCode.INSUFFICIENT_RATE_OBSERVATIONS,
        reducer=_rate_reducer,
        parameter_schema=RateParameters,
        minimum_observations=3,
        fixture_nodes=("tests/test_scientific_methods.py::test_rate_independent_goldens",),
    ),
    "min:v1": MethodDefinition(
        name="min:v1",
        version=1,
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
        empty_reason=ReasonCode.NO_ELIGIBLE_OBSERVATIONS,
        reducer=lambda spec, event: _Last(),
        parameter_schema=EmptyParameters,
        fixture_nodes=("tests/test_scientific_methods.py::test_last_takes_the_latest_native_time",),
        tie_reason=ReasonCode.TIED_WINNING_TIME,
    ),
    "event_value:v1": MethodDefinition(
        name="event_value:v1",
        version=1,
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


def input_context_reason(
    spec_input: SpecInput, window: Window, run_input: RunEvaluationInput
) -> ReasonCode | None:
    """Return the first unresolved acquisition or window context of one input."""
    context = _input_context(spec_input, window, run_input)
    return context if isinstance(context, ReasonCode) else None


def _input_context(
    spec_input: SpecInput, window: Window, run_input: RunEvaluationInput
) -> tuple[UUID, ResolvedInterval | ResolvedEventInstant | None] | ReasonCode:
    instance = run_input.window_instance
    if isinstance(instance, Unresolved) and instance.reason == ReasonCode.HARVEST_CONTINUOUS_RUN:
        return instance.reason
    acquisition = run_input.acquisition
    acquisition_selection = spec_input.acquisition_selection
    if isinstance(acquisition_selection, ExplicitAcquisitions):
        binding = next(
            (item for item in acquisition_selection.bindings if item.run_id == run_input.run_id),
            None,
        )
        if binding is None:
            return ReasonCode.ACQUISITION_BINDING_MISSING
        if (
            isinstance(acquisition, ResolvedAcquisition)
            and acquisition.acquisition_id != binding.acquisition_id
        ):
            raise ValueError("resolved acquisition contradicts the explicit binding")
    if isinstance(acquisition, Unresolved):
        return _slot_reason(acquisition, ACQUISITION_REASONS, "acquisition")

    window_kind = window.kind
    if window.kind == "all" or window.kind == "interval":
        if instance is not None:
            raise ValueError(f"a window of kind {window_kind!r} takes no window_instance")
        return acquisition.acquisition_id, None
    if window.kind == "event_span":
        bound_ids = []
        for selector in (window.start, window.end):
            event_id = None
            if isinstance(selector, ExplicitEvents):
                binding = next(
                    (item for item in selector.bindings if item.run_id == run_input.run_id), None
                )
                if binding is None:
                    return ReasonCode.EVENT_BINDING_MISSING
                event_id = binding.event_id
            bound_ids.append(event_id)
        if isinstance(instance, Unresolved):
            return _slot_reason(
                instance, EVENT_REASONS | {ReasonCode.EVENT_SPAN_REVERSED}, "window_instance"
            )
        if not isinstance(instance, ResolvedInterval) or instance.event_ids is None:
            raise ValueError("an event_span needs a resolved interval with both event IDs")
        if any(
            a is not None and a != b for a, b in zip(bound_ids, instance.event_ids, strict=True)
        ):
            raise ValueError("resolved event_span contradicts the explicit binding")
        return acquisition.acquisition_id, instance
    selector = window.phase if window.kind == "phase" else window.event
    bound_id = None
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
        bound_id = binding.phase_id if isinstance(binding, RunPhaseBinding) else binding.event_id
    if isinstance(instance, Unresolved):
        allowed = PHASE_REASONS if window_kind == "phase" else EVENT_REASONS
        return _slot_reason(instance, allowed, "window_instance")
    expected = ResolvedInterval if window_kind == "phase" else ResolvedEventInstant
    if not isinstance(instance, expected):
        raise ValueError(f"a window of kind {window_kind!r} needs a {expected.__name__}")
    instance_id = instance.phase_id if isinstance(instance, ResolvedInterval) else instance.event_id
    if bound_id is not None and instance_id != bound_id:
        raise ValueError(f"resolved {window_kind} contradicts the explicit binding")
    return acquisition.acquisition_id, instance


def selection_bounds(
    spec: ScientificSpecV1, instance: ResolvedInterval | ResolvedEventInstant | Unresolved | None
) -> tuple[Fraction, Fraction] | None:
    """Return the exact inclusive time bounds of a resolved selection."""
    if isinstance(instance, ResolvedEventInstant) and spec.calculation.method == "event_value:v1":
        event = Fraction(instance.time_hours)
        parameters = spec.calculation.parameters
        tolerance = Fraction(parameters.tolerance_hours)
        return (
            event if parameters.selection == "next" else event - tolerance,
            event if parameters.selection == "prior" else event + tolerance,
        )
    if isinstance(instance, ResolvedInterval):
        return Fraction(instance.start_hours), Fraction(instance.end_hours)
    window = spec.selection.window
    if window.kind == "interval":
        return Fraction(window.start_hours), Fraction(window.end_hours)
    return None


class _ResultFields(TypedDict):
    value: float | None
    reason: ReasonCode | None
    origin_ids: tuple[str, ...]
    tie_count: int | None
    time_hours: float | None
    event_time_hours: float | None
    distance_hours: float | None
    implementation_digest: str
    titer_basis: TiterBasis | None
    titer_partners: tuple[TiterPartner, ...] | None


def evaluate(spec: ScientificSpecV1, run_input: RunEvaluationInput) -> ScalarResult:
    """Reduce one run's observations under the spec's method.

    Raises:
        ValueError: the input contradicts the spec or itself, which is a caller defect
            rather than a scientific outcome: an observation from another acquisition,
            values declared in a unit other than the spec's output unit, a window
            instance that does not fit the window kind, or a reason in the wrong slot.
    """
    method = spec.calculation.method
    definition = METHOD_REGISTRY[method]
    is_rate = method == "rate:v1"
    if spec.input.source_kind not in definition.allowed_source_kinds:
        raise ValueError(f"{definition.name} does not accept {spec.input.source_kind}")
    window = spec.selection.window
    context = definition.output_unit_rule(spec, run_input) or _input_context(
        spec.input, window, run_input
    )
    if isinstance(context, ReasonCode):
        return _non_value(
            spec,
            run_input,
            context,
            RateObservationAccounting() if is_rate else ObservationAccounting(),
        )

    acquisition_id, instance = context
    allowed_quality = set(spec.selection.quality)
    reducer = definition.reducer(
        spec, instance if isinstance(instance, ResolvedEventInstant) else None
    )
    bounds = selection_bounds(spec, instance)
    untimed = reducer if bounds is None and isinstance(reducer, (_Extremum, _SampleMean)) else None
    rate = reducer if isinstance(reducer, RateFit) else None
    log_fit = rate is not None and rate.logarithmic
    counts = dict.fromkeys(ObservationAccounting.__dataclass_fields__, 0)
    if is_rate:
        counts["nonpositive"] = 0

    missing_partner = None
    for observation in run_input.observations:
        if observation.acquisition_id != acquisition_id:
            raise ValueError(
                f"observation {observation.origin_id} belongs to acquisition "
                f"{observation.acquisition_id}, not the resolved {acquisition_id}"
            )
        value, time = observation.value, observation.time_hours
        if observation.quality not in allowed_quality:
            counts["quality_excluded"] += 1
            continue
        reading = classify_reading(value)
        if observation.censoring is not None or value is None or reading == "missing":
            counts["missing_value"] += 1
        elif time is None:
            if untimed is None:
                counts["untimed"] += 1
            elif reading == "nonfinite":
                counts["non_finite"] += 1
            elif observation.titer_partner and observation.titer_partner.value is None:
                missing_partner = missing_partner or observation.titer_partner
                counts["missing_value"] += 1
            else:
                untimed.observe(observation, value)
                counts["included"] += 1
        elif bounds is not None and not bounds[0] <= Fraction(time) <= bounds[1]:
            counts["outside_window"] += 1
        elif reading == "nonfinite":
            counts["non_finite"] += 1
        elif observation.titer_partner and observation.titer_partner.value is None:
            missing_partner = missing_partner or observation.titer_partner
            counts["missing_value"] += 1
        elif log_fit and value <= 0:
            counts["nonpositive"] += 1
        else:
            reducer.observe(observation, value, time)
            counts["included"] += 1

    accounting = (RateObservationAccounting if is_rate else ObservationAccounting)(**counts)
    fit = rate.unavailable() if rate is not None else None
    if missing_partner is not None:
        reason = (
            ReasonCode.TITER_PARTNER_AMBIGUOUS
            if missing_partner.ambiguous
            else ReasonCode.TITER_PARTNER_MISSING
        )
        return _non_value(spec, run_input, reason, accounting, partner=missing_partner)
    if accounting.non_finite:
        return _non_value(spec, run_input, ReasonCode.NON_FINITE_VALUE, accounting, fit)
    if accounting.untimed and bounds is None and not is_rate:
        return _non_value(spec, run_input, ReasonCode.UNTIMED_OBSERVATION, accounting)
    if accounting.included < definition.minimum_observations:
        return _non_value(spec, run_input, definition.empty_reason, accounting, fit)

    reduced = reducer.finish()
    tie_reason = definition.tie_reason if (reduced.tie_count or 0) > 1 else None
    outcome = Outcome.AMBIGUOUS if tie_reason is not None else reduced.outcome
    fields = _ResultFields(
        value=None if tie_reason is not None else reduced.value,
        reason=tie_reason or reduced.reason,
        origin_ids=reduced.origin_ids,
        tie_count=reduced.tie_count,
        time_hours=reduced.time_hours,
        event_time_hours=reduced.event_time_hours,
        distance_hours=reduced.distance_hours,
        implementation_digest=definition.implementation_digest,
        titer_basis=spec.input.titer_basis,
        titer_partners=reduced.titer_partners,
    )
    args = (run_input.run_id, method, outcome, accounting)
    if reduced.fit is not None:
        return RateScalarResult(*args, **fields, fit=reduced.fit)
    return ScalarResult(*args, **fields)


def _non_value(
    spec: ScientificSpecV1,
    run_input: RunEvaluationInput,
    reason: ReasonCode,
    accounting: ObservationAccounting,
    fit: RateFitEvidence | None = None,
    *,
    partner: TiterPartner | None = None,
) -> ScalarResult:
    method = spec.calculation.method
    args = (run_input.run_id, method, REASON_OUTCOME[reason], accounting)
    if method == "rate:v1":
        return RateScalarResult(*args, reason=reason, fit=fit or RateFitEvidence())
    return ScalarResult(
        *args,
        reason=reason,
        titer_basis=spec.input.titer_basis,
        titer_partners=(partner,) if partner else None,
    )
