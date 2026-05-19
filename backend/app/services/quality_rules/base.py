"""Shared quality-rule types."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, TypedDict

from app.core.quality import ValidationFlag
from app.models.domain import MeasurementNormalized, MeasurementType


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
