"""Existing min/max range validation as a quality rule."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.models.domain import MeasurementType
from app.services.quality_rules.base import (
    RuleEvaluation,
    RulePoints,
    evaluate_bounds,
    reject_unknown_params,
)


class RangeRule:
    """Flag values outside MeasurementType valid_range_min/max."""

    code = "range"
    single_value = True

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate range rule parameters."""
        reject_unknown_params(self.code, params, ())

    def evaluate(
        self,
        points: RulePoints,
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return below_range and above_range flags."""
        self.validate_config(params)
        minimum, maximum = metric_type.valid_range_min, metric_type.valid_range_max
        return evaluate_bounds(
            points,
            minimum=float(minimum) if minimum is not None else None,
            maximum=float(maximum) if maximum is not None else None,
            kind=self.code,
            severity=severity,
            messages=(
                "Value fell below the configured minimum",
                "Value exceeds the configured maximum",
            ),
        )
