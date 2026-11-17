"""Existing min/max range validation as a quality rule."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.quality import build_validation_flag
from app.models.domain import MeasurementType
from app.services.quality_rules.base import RuleEvaluation, RulePoints, reject_unknown_params


class RangeRule:
    """Flag values outside MeasurementType valid_range_min/max."""

    code = "range"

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
        results: list[RuleEvaluation] = []
        values = points.value.tolist()
        for point in points.with_value():
            value = values[point]
            if metric_type.valid_range_min is not None and value < float(
                metric_type.valid_range_min
            ):
                results.append(
                    {
                        "point": point,
                        "flag": build_validation_flag(
                            rule="below_range",
                            severity=severity,
                            message="Value fell below the configured minimum",
                            params={
                                "value": value,
                                "min": float(metric_type.valid_range_min),
                            },
                        ),
                    }
                )
            if metric_type.valid_range_max is not None and value > float(
                metric_type.valid_range_max
            ):
                results.append(
                    {
                        "point": point,
                        "flag": build_validation_flag(
                            rule="above_range",
                            severity=severity,
                            message="Value exceeds the configured maximum",
                            params={
                                "value": value,
                                "max": float(metric_type.valid_range_max),
                            },
                        ),
                    }
                )
        return results
