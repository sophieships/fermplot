"""Shared quality-rule types and config-validation helpers."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict

import numpy as np

from app.core.quality import ValidationFlag, build_validation_flag
from app.models.domain import MeasurementType


@dataclass(frozen=True)
class RulePoints:
    """The points one rule evaluation sees, in time order, as arrays of equal length.

    ``value`` is in the metric's canonical unit when one is defined and is NaN where the
    source reported no usable number. A rule names a point by its position in these arrays.
    """

    time_hours: np.ndarray
    value: np.ndarray

    @classmethod
    def of(cls, time_hours: Sequence[float], value: Sequence[float | None]) -> RulePoints:
        """Build points from parallel sequences; a value of None becomes NaN."""
        times = np.asarray(time_hours, dtype=np.float64)
        values = np.asarray(value, dtype=np.float64)
        if times.ndim != 1 or times.shape != values.shape:
            raise ValueError("time_hours and value must be one-dimensional and equally long")
        return cls(times, values)

    def with_value(self) -> list[int]:
        """Return the positions that hold a number."""
        return np.flatnonzero(~np.isnan(self.value)).tolist()


def reject_unknown_params(
    rule_code: str,
    params: Mapping[str, Any],
    supported: Iterable[str],
) -> None:
    """Reject params with keys outside a rule's supported set."""
    supported_keys = set(supported)
    unknown = sorted(str(key) for key in params if key not in supported_keys)
    if unknown:
        raise ValueError(f"{rule_code} rule does not accept params: {', '.join(unknown)}")


def require_finite(value: float, message: str) -> None:
    """Reject a NaN/inf value that would silently break ingestion comparisons."""
    if not math.isfinite(value):
        raise ValueError(message)


class RuleConfig(TypedDict):
    """Validated rule configuration with all defaults applied."""

    rule: str
    params: dict[str, Any]
    severity: str


class RuleEvaluation(TypedDict):
    """One rule flag attached to the point at one position of the evaluated arrays."""

    point: int
    flag: ValidationFlag


def evaluate_bounds(
    points: RulePoints,
    *,
    minimum: float | None,
    maximum: float | None,
    kind: str,
    severity: str,
    messages: tuple[str, str],
) -> list[RuleEvaluation]:
    """Return one directional flag for each bound a reading crosses."""
    if minimum is None and maximum is None:
        return []
    # Rows preserve reading order, including when a reading crosses both bounds.
    crossed = np.zeros((len(points.value), 2), dtype=bool)
    if minimum is not None:
        np.less(points.value, minimum, out=crossed[:, 0])
    if maximum is not None:
        np.greater(points.value, maximum, out=crossed[:, 1])

    bounds = (("below", "min", minimum), ("above", "max", maximum))
    results: list[RuleEvaluation] = []
    for point, side in np.argwhere(crossed).tolist():
        direction, key, bound = bounds[side]
        results.append(
            {
                "point": point,
                "flag": build_validation_flag(
                    rule=f"{direction}_{kind}",
                    severity=severity,
                    message=messages[side],
                    params={"value": float(points.value[point]), key: bound},
                ),
            }
        )
    return results


class RuleProtocol(Protocol):
    """Quality rule implementation contract."""

    code: str
    single_value: bool

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate rule-specific configuration parameters."""

    def evaluate(
        self,
        points: RulePoints,
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return flags for points that violate this rule."""
