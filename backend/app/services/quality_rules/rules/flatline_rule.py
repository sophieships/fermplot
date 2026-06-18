"""Flatline detection quality rule."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.core.quality import build_validation_flag
from app.models.domain import MeasurementNormalized, MeasurementType
from app.services.quality_rules.base import (
    RuleEvaluation,
    reject_unknown_params,
    require_finite,
)


class FlatlineRule:
    """Flag long runs of nearly unchanged numeric values."""

    code = "flatline"
    _SUPPORTED_PARAMS = ("min_consecutive", "epsilon")

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate flatline detection parameters."""
        reject_unknown_params(self.code, params, self._SUPPORTED_PARAMS)
        min_consecutive = params.get("min_consecutive", 10)
        if isinstance(min_consecutive, bool):
            raise ValueError("flatline.min_consecutive must be a positive integer")
        if isinstance(min_consecutive, float):
            require_finite(min_consecutive, "flatline.min_consecutive must be a positive integer")
        try:
            min_consecutive_value = int(min_consecutive)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("flatline.min_consecutive must be a positive integer") from exc
        if min_consecutive_value <= 0 or min_consecutive_value != min_consecutive:
            raise ValueError("flatline.min_consecutive must be a positive integer")

        try:
            epsilon = float(params.get("epsilon", 0.01))
        except (TypeError, ValueError) as exc:
            raise ValueError("flatline.epsilon must be >= 0") from exc
        require_finite(epsilon, "flatline.epsilon must be >= 0")
        if epsilon < 0:
            raise ValueError("flatline.epsilon must be >= 0")

    def evaluate(
        self,
        rows: Sequence[MeasurementNormalized],
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return flatline flags for rows inside long flat spans."""
        self.validate_config(params)
        min_consecutive = int(params.get("min_consecutive", 10))
        epsilon = float(params.get("epsilon", 0.01))
        numeric_rows = [row for row in rows if row.value_numeric is not None]
        results: list[RuleEvaluation] = []
        span: list[MeasurementNormalized] = []
        previous_value: float | None = None
        for row in numeric_rows:
            value = float(row.value_numeric)
            if previous_value is None or abs(value - previous_value) <= epsilon:
                span.append(row)
            else:
                results.extend(self._flags_for_span(span, min_consecutive, epsilon, severity))
                span = [row]
            previous_value = value
        results.extend(self._flags_for_span(span, min_consecutive, epsilon, severity))
        return results

    def _flags_for_span(
        self,
        span: Sequence[MeasurementNormalized],
        min_consecutive: int,
        epsilon: float,
        severity: str,
    ) -> list[RuleEvaluation]:
        if len(span) < min_consecutive:
            return []
        return [
            {
                "row": row,
                "flag": build_validation_flag(
                    rule=self.code,
                    severity=severity,
                    message="Value is flat across a long consecutive span",
                    params={
                        "min_consecutive": min_consecutive,
                        "epsilon": epsilon,
                        "span_start_time_hours": span[0].time_hours,
                        "span_end_time_hours": span[-1].time_hours,
                    },
                ),
            }
            for row in span
        ]
