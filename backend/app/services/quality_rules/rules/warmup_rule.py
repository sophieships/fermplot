"""Warmup-window quality rule."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.core.quality import build_validation_flag
from app.models.domain import MeasurementNormalized, MeasurementType
from app.services.quality_rules.base import RuleEvaluation


class WarmupRule:
    """Flag early points within a configured warmup duration."""

    code = "warmup"

    def evaluate(
        self,
        rows: Sequence[MeasurementNormalized],
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return warmup flags for early numeric points."""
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
