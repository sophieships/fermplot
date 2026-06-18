"""Hard physical-bound quality rule."""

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


class ImpossibleRule:
    """Flag values outside configured hard physical bounds."""

    code = "impossible"
    _SUPPORTED_PARAMS = ("hard_min", "hard_max")

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate hard physical bound parameters."""
        reject_unknown_params(self.code, params, self._SUPPORTED_PARAMS)
        hard_min = params.get("hard_min")
        hard_max = params.get("hard_max")
        if hard_min is None and hard_max is None:
            raise ValueError("impossible rule requires hard_min or hard_max")
        try:
            min_value = float(hard_min) if hard_min is not None else None
            max_value = float(hard_max) if hard_max is not None else None
        except (TypeError, ValueError) as exc:
            raise ValueError("impossible hard_min and hard_max must be numeric") from exc
        if min_value is not None:
            require_finite(min_value, "impossible hard_min must be a finite number")
        if max_value is not None:
            require_finite(max_value, "impossible hard_max must be a finite number")
        if min_value is not None and max_value is not None and min_value > max_value:
            raise ValueError("impossible hard_min must be <= hard_max")

    def evaluate(
        self,
        rows: Sequence[MeasurementNormalized],
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return impossible-value flags."""
        self.validate_config(params)
        hard_min = params.get("hard_min")
        hard_max = params.get("hard_max")
        min_value = float(hard_min) if hard_min is not None else None
        max_value = float(hard_max) if hard_max is not None else None
        results: list[RuleEvaluation] = []
        for row in rows:
            if row.value_numeric is None:
                continue
            value = float(row.value_numeric)
            if (min_value is not None and value < min_value) or (
                max_value is not None and value > max_value
            ):
                results.append(
                    {
                        "row": row,
                        "flag": build_validation_flag(
                            rule=self.code,
                            severity=severity,
                            message="Value is outside hard physical bounds",
                            params={
                                "value": row.value_numeric,
                                "hard_min": min_value,
                                "hard_max": max_value,
                            },
                        ),
                    }
                )
        return results
