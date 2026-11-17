"""Shared quality-rule types and config-validation helpers."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict

import numpy as np

from app.core.quality import ValidationFlag
from app.models.domain import MeasurementType


@dataclass(frozen=True)
class RulePoints:
    """The points one rule evaluation sees, in time order, as arrays of equal length.

    ``value`` is in the metric's canonical unit and is NaN where the source reported no
    usable number, as a channel row stores it; rules pass over those points. A rule names
    a point by its position in these arrays.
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


class RuleConfig(TypedDict, total=False):
    """Persisted rule configuration shape."""

    rule: str
    params: dict[str, Any]
    severity: str


class RuleEvaluation(TypedDict):
    """One rule flag attached to the point at one position of the evaluated arrays."""

    point: int
    flag: ValidationFlag


class RuleProtocol(Protocol):
    """Quality rule implementation contract."""

    code: str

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
