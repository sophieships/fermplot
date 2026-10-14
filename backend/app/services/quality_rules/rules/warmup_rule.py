"""Warmup-window quality rule."""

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


class WarmupRule:
    """Flag early points within a configured warmup duration.

    With ``min_deviation`` set, a point inside the window is flagged only when it differs
    from the first value after the window by at least that much, so a run that starts at
    its setpoint is not flagged.
    """

    code = "warmup"
    _SUPPORTED_PARAMS = ("duration_hours", "min_deviation")

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate warmup-window parameters."""
        reject_unknown_params(self.code, params, self._SUPPORTED_PARAMS)
        try:
            duration_hours = float(params.get("duration_hours", 0.25))
        except (TypeError, ValueError) as exc:
            raise ValueError("warmup.duration_hours must be >= 0") from exc
        require_finite(duration_hours, "warmup.duration_hours must be >= 0")
        if duration_hours < 0:
            raise ValueError("warmup.duration_hours must be >= 0")

        min_deviation = params.get("min_deviation")
        if min_deviation is None:
            return
        try:
            min_deviation_value = float(min_deviation)
        except (TypeError, ValueError) as exc:
            raise ValueError("warmup.min_deviation must be >= 0") from exc
        require_finite(min_deviation_value, "warmup.min_deviation must be >= 0")
        if min_deviation_value < 0:
            raise ValueError("warmup.min_deviation must be >= 0")

    def evaluate(
        self,
        rows: Sequence[MeasurementNormalized],
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return warmup flags for early numeric points."""
        self.validate_config(params)
        duration_hours = float(params.get("duration_hours", 0.25))
        flag_params: dict[str, Any] = {"duration_hours": duration_hours}
        min_deviation: float | None = None
        settled: float | None = None
        if params.get("min_deviation") is not None:
            min_deviation = float(params["min_deviation"])
            settled = next(
                (
                    float(row.value_numeric)
                    for row in rows
                    if row.value_numeric is not None
                    and row.time_hours is not None
                    and row.time_hours > duration_hours
                ),
                None,
            )
            if settled is None:
                return []
            flag_params |= {"min_deviation": min_deviation, "settled_value": settled}
        results: list[RuleEvaluation] = []
        for row in rows:
            if row.value_numeric is None or row.time_hours is None:
                continue
            if not 0 <= row.time_hours <= duration_hours:
                continue
            if settled is not None and abs(float(row.value_numeric) - settled) < min_deviation:
                continue
            results.append(
                {
                    "row": row,
                    "flag": build_validation_flag(
                        rule=self.code,
                        severity=severity,
                        message="Value is inside the configured warmup window",
                        params={"time_hours": row.time_hours, **flag_params},
                    ),
                }
            )
        return results
