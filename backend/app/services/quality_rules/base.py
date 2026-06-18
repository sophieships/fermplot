"""Shared quality-rule types and config-validation helpers."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol, TypedDict

from app.core.quality import ValidationFlag
from app.models.domain import MeasurementNormalized, MeasurementType


def reject_unknown_params(
    rule_code: str,
    params: Mapping[str, Any],
    supported: Iterable[str],
) -> None:
    """Reject params with keys outside a rule's supported set."""
    unknown = sorted(str(key) for key in params if key not in set(supported))
    if unknown:
        raise ValueError(f"{rule_code} rule does not accept params: {', '.join(unknown)}")


def require_finite(value: float, message: str) -> float:
    """Reject NaN/inf bounds that would silently break ingestion comparisons."""
    if not math.isfinite(value):
        raise ValueError(message)
    return value


class RuleConfig(TypedDict, total=False):
    """Persisted rule configuration shape."""

    rule: str
    params: dict[str, Any]
    severity: str


class RuleEvaluation(TypedDict):
    """One rule flag attached to one normalized row."""

    row: MeasurementNormalized
    flag: ValidationFlag


class RuleProtocol(Protocol):
    """Quality rule implementation contract."""

    code: str

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate rule-specific configuration parameters."""

    def evaluate(
        self,
        rows: Sequence[MeasurementNormalized],
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return flags for rows that violate this rule."""
