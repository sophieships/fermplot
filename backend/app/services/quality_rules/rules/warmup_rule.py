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
    """Flag early points within a configured warmup duration."""

    code = "warmup"
    _SUPPORTED_PARAMS = ("duration_hours",)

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
        results: list[RuleEvaluation] = []
        for row in rows:
            if row.value_numeric is None or row.time_hours is None:
                continue
            if 0 <= row.time_hours <= duration_hours:
                results.append(
                    {
                        "row": row,
                        "flag": build_validation_flag(
                            rule=self.code,
                            severity=severity,
                            message="Value is inside the configured warmup window",
                            params={
                                "time_hours": row.time_hours,
                                "duration_hours": duration_hours,
                            },
                        ),
                    }
                )
        return results
