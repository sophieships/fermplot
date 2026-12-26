"""Unit means and conversions between the analysis and reporting scales."""

import math
from collections.abc import Sequence
from decimal import Context, Decimal, Overflow, localcontext
from fractions import Fraction
from functools import cached_property
from itertools import pairwise

import numpy as np

_LOGARITHM = Context(prec=60)


def reported_exp(value: float | Decimal, context: Context | None = None) -> float:
    """Back-transform a log estimate or bound to a positive, finite binary64 value.

    Raises:
        OverflowError: The result overflows or rounds to zero.
    """
    try:
        result = float(value.exp(context)) if isinstance(value, Decimal) else math.exp(value)
    except Overflow as exc:
        raise OverflowError("math range error") from exc
    if not 0 < result < math.inf:
        raise OverflowError("math range error")
    return result


def response_origin(values: np.ndarray) -> float:
    """Choose the point in the response range closest to zero."""
    return max(float(values.min()), min(0.0, float(values.max())))


def response_floor(x: np.ndarray, y: np.ndarray, centered: float, spacing: float) -> float:
    """Exclude a dominant two-level offset from the input precision check."""
    eps = float(np.finfo(float).eps)
    # A block or treatment shift can consume more than half the significand
    # without affecting the precision of differences within either level.
    if spacing < math.sqrt(eps) * centered and np.all(x[:, 0] == 1):
        for col in x[:, 1:].T:
            first = col == col[0]
            if first.all() or np.ptp(col[~first]) != 0:
                continue
            within = y - np.where(first, y[0], y[~first][0])
            size = math.hypot(*within.tolist())
            if 0 < size < math.sqrt(eps) * centered:
                centered = size
                break
    return min(eps * centered, spacing / 4)


def _decimal_mean(decimals: Sequence[Decimal], *, log_scale: bool) -> Fraction:
    if log_scale:
        decimals = [value.ln(_LOGARITHM) for value in decimals]
    return sum(map(Fraction, decimals), Fraction()) / len(decimals)


def _last_place(value: float) -> Decimal:
    """Return the place value of the last nonzero digit of the shortest round-trip decimal."""
    number = Decimal(str(float(value))).normalize()
    return Decimal((0, (1,), number.adjusted() - len(number.as_tuple().digits) + 1))


class ReadingMeans:
    """Average each unit on the represented and recorded scales before centering."""

    def __init__(self, groups: Sequence[Sequence[float]], *, log_scale: bool) -> None:
        self.groups, self.log_scale = groups, log_scale

    @cached_property
    def represented(self) -> list[Fraction]:
        """Return means on the supplied binary64 readings, before restoring any origin."""
        if self.log_scale:
            return [round(value, 40) for value in self.log_means]
        return [
            Fraction(group[0])
            if len(group) == 1
            else sum(map(Fraction, group), Fraction()) / len(group)
            for group in self.groups
        ]

    @cached_property
    def log_means(self) -> list[Fraction]:
        """Preserve the guard digits until any projection onto an error stratum."""
        with localcontext(prec=50):
            return [
                Fraction(sum((Decimal.from_float(v).ln() for v in group), Decimal(0)) / len(group))
                for group in self.groups
            ]

    @cached_property
    def recorded(self) -> list[Fraction]:
        """Return the recorded-decimal means for the numerical zero checks."""
        return [
            _decimal_mean([Decimal(str(float(v))) for v in group], log_scale=self.log_scale)
            for group in self.groups
        ]

    @cached_property
    def resolved(self) -> list[Fraction]:
        """Preserve the binary reading when its last decimal digit is unresolved."""
        return [
            _decimal_mean(
                [
                    Decimal(str(float(v)))
                    if Decimal(math.ulp(v)) <= _last_place(v)
                    else Decimal.from_float(float(v))
                    for v in group
                ],
                log_scale=self.log_scale,
            )
            for group in self.groups
        ]


class UnitMeans(ReadingMeans):
    """Keep the low part of each centered observation for residual refinement."""

    def __init__(self, groups: list[list[float]], *, log_scale: bool) -> None:
        super().__init__(groups, log_scale=log_scale)
        self.single = not log_scale and all(len(g) == 1 for g in groups)
        if self.single:
            self.reported = [float(g[0]) for g in groups]
            values = np.array(self.reported)
            self.origin = response_origin(values)
            self.centered = values - self.origin
            self.low = np.array(
                [
                    math.fsum((v, -self.origin, -h))
                    for v, h in zip(self.reported, self.centered.tolist(), strict=True)
                ]
            )
            return
        self.reported = [float(value) for value in self.represented]
        if log_scale:
            reference = max(min(self.represented), min(Fraction(), max(self.represented)))
            self.origin = float(reference)
        else:
            self.origin = response_origin(np.array(self.reported))
            reference = Fraction(self.origin)
        self.centered, self.low = centered_parts(self.represented, reference)

    @cached_property
    def conversion(self) -> np.ndarray | None:
        """Accept decimal zero evidence only for small, local changes in unit means."""
        if self.single:
            changes = np.array(
                [float(Decimal(str(v)) - Decimal.from_float(v)) for v in self.reported]
            )
            return changes if 0 < math.hypot(*changes.tolist()) <= self.spacing / 4 else None
        changes = np.array(
            [
                float(record - binary)
                for record, binary in zip(self.recorded, self.represented, strict=True)
            ]
        )
        # Cancellation can make a raw mean much more precise than its members.
        # Require their last recorded digits to be distinguishable, including
        # the units digit for large integers whose decimal ends in zeros.
        for group, delta, mean in zip(self.groups, changes, self.reported, strict=True):
            if abs(delta) <= math.ulp(1.0 if self.log_scale else mean):
                continue
            if self.log_scale or any(
                math.ulp(v) > 1 or Decimal(math.ulp(v)) > _last_place(v) for v in group
            ):
                return None
        ordered = sorted(set(round(v, 40) if self.log_scale else v for v in self.recorded))
        gap = min((float(b - a) for a, b in pairwise(ordered)), default=math.inf)
        return changes if 0 < math.hypot(*changes.tolist()) <= gap / 4 else None

    @cached_property
    def spacing(self) -> float:
        if self.single:
            return float(np.diff(np.unique(self.reported)).min(initial=math.inf))
        ordered = sorted(set(self.represented))
        return min((float(b - a) for a, b in pairwise(ordered)), default=math.inf)


def centered_parts(values: list[Fraction], reference: Fraction) -> tuple[np.ndarray, np.ndarray]:
    """Retain a second binary64 part of each difference, even at a distant origin."""
    differences = [value - reference for value in values]
    high = np.array([float(value) for value in differences])
    low = np.array(
        [float(v - Fraction(h)) for v, h in zip(differences, high.tolist(), strict=True)]
    )
    return high, low


def _project(values: list[Fraction], rows: np.ndarray, whole: bool) -> list[Fraction]:
    out = [Fraction()] * len(values)
    for group in rows.tolist():
        mean = sum((values[i] for i in group), Fraction()) / len(group)
        for i in group:
            out[i] = mean if whole else values[i] - mean
    return out


class StratumMeans(ReadingMeans):
    """Plot means or within-plot deviations computed before the two scales mix."""

    def __init__(
        self, means: UnitMeans | None, y: np.ndarray, rows: np.ndarray, *, whole: bool
    ) -> None:
        units = means or ReadingMeans([[v] for v in y.tolist()], log_scale=False)
        super().__init__(units.groups, log_scale=units.log_scale)
        self._units, self._rows, self._whole = units, rows, whole
        self.conversion = None
        if means is not None and means.conversion is not None:
            self.conversion = np.array(
                [float(d - b) for d, b in zip(self.recorded, self.represented, strict=True)]
            )
        reference = max(min(self.represented), min(Fraction(), max(self.represented)))
        self.origin = float(reference)
        self.centered, self.low = centered_parts(self.represented, reference)
        ordered = sorted(set(self.represented))
        self.spacing = min((float(b - a) for a, b in pairwise(ordered)), default=math.inf)

    @cached_property
    def represented(self) -> list[Fraction]:
        if self.log_scale:
            return [round(v, 40) for v in _project(self._units.log_means, self._rows, self._whole)]
        return _project(self._units.represented, self._rows, self._whole)

    @cached_property
    def recorded(self) -> list[Fraction]:
        return _project(self._units.recorded, self._rows, self._whole)

    @cached_property
    def resolved(self) -> list[Fraction]:
        return _project(self._units.resolved, self._rows, self._whole)
