"""Existing min/max range validation as a quality rule."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.core.quality import build_validation_flag
from app.models.domain import MeasurementNormalized, MeasurementType
from app.services.quality_rules.base import RuleEvaluation


class RangeRule:
    """Flag values outside MeasurementType valid_range_min/max."""

    code = "range"

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate range rule parameters."""
        if params:
            keys = ", ".join(sorted(str(key) for key in params))
            raise ValueError(f"range rule does not accept params: {keys}")

    def evaluate(
        self,
        rows: Sequence[MeasurementNormalized],
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return below_range and above_range flags."""
        self.validate_config(params)
        results: list[RuleEvaluation] = []
        for row in rows:
            if row.value_numeric is None:
                continue
            if (
                metric_type.valid_range_min is not None
                and row.value_numeric < float(metric_type.valid_range_min)
            ):
                results.append(
                    {
                        "row": row,
                        "flag": build_validation_flag(
                            rule="below_range",
                            severity=severity,
                            message="Value fell below the configured minimum",
                            params={
                                "value": row.value_numeric,
                                "min": float(metric_type.valid_range_min),
                            },
                        ),
                    }
                )
            if (
                metric_type.valid_range_max is not None
                and row.value_numeric > float(metric_type.valid_range_max)
            ):
                results.append(
                    {
                        "row": row,
                        "flag": build_validation_flag(
                            rule="above_range",
                            severity=severity,
                            message="Value exceeds the configured maximum",
                            params={
                                "value": row.value_numeric,
                                "max": float(metric_type.valid_range_max),
                            },
                        ),
                    }
                )
        return results
