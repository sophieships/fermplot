"""Flatline detection quality rule."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from typing import Any

from app.core.quality import build_validation_flag
from app.models.domain import MeasurementType
from app.services.quality_rules.base import (
    RuleEvaluation,
    RulePoints,
    reject_unknown_params,
    require_finite,
)


class FlatlineRule:
    """Flag long runs of nearly unchanged numeric values.

    A point is flat when it lies in at least ``min_consecutive`` consecutive numeric points
    whose maximum minus minimum is at most ``epsilon``. Flat windows that share a point are
    reported as one span, so a span can cover a wider range than ``epsilon``.
    """

    code = "flatline"
    single_value = False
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
        points: RulePoints,
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return flatline flags for points inside long flat spans."""
        self.validate_config(params)
        min_consecutive = int(params.get("min_consecutive", 10))
        epsilon = float(params.get("epsilon", 0.01))
        positions = points.with_value()
        all_values = points.value.tolist()
        times = points.time_hours.tolist()
        values = [all_values[point] for point in positions]
        spans: list[tuple[int, int]] = []
        highest: deque[int] = deque()
        lowest: deque[int] = deque()
        left = 0
        for right, value in enumerate(values):
            while highest and values[highest[-1]] <= value:
                highest.pop()
            highest.append(right)
            while lowest and values[lowest[-1]] >= value:
                lowest.pop()
            lowest.append(right)
            while values[highest[0]] - values[lowest[0]] > epsilon:
                left += 1
                if highest[0] < left:
                    highest.popleft()
                if lowest[0] < left:
                    lowest.popleft()
            if right - left + 1 < min_consecutive:
                continue
            if spans and left <= spans[-1][1]:
                spans[-1] = (spans[-1][0], right)
            else:
                spans.append((left, right))
        results: list[RuleEvaluation] = []
        for first, last in spans:
            span = positions[first : last + 1]
            results.extend(
                {
                    "point": point,
                    "flag": build_validation_flag(
                        rule=self.code,
                        severity=severity,
                        message="Value is flat across a long consecutive span",
                        params={
                            "min_consecutive": min_consecutive,
                            "epsilon": epsilon,
                            "span_start_time_hours": times[span[0]],
                            "span_end_time_hours": times[span[-1]],
                        },
                    ),
                }
                for point in span
            )
        return results
