"""Flatline detection quality rule."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.core.quality import build_validation_flag
from app.models.domain import MeasurementNormalized, MeasurementType
from app.services.quality_rules.base import RuleEvaluation


class FlatlineRule:
    """Flag long runs of nearly unchanged numeric values."""

    code = "flatline"

    def evaluate(
        self,
        rows: Sequence[MeasurementNormalized],
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return flatline flags for rows inside long flat spans."""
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
