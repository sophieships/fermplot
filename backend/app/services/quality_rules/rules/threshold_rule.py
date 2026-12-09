"""Advisory thresholds for numeric readings."""

from collections.abc import Mapping
from typing import Any

from app.models.domain import MeasurementType
from app.services.quality_rules.base import (
    RuleEvaluation,
    RulePoints,
    evaluate_bounds,
    reject_unknown_params,
    require_finite,
)


class ThresholdRule:
    """Flag readings outside configured thresholds for review."""

    code = "threshold"
    single_value = True

    def _config(self, params: Mapping[str, Any]) -> tuple[float | None, float | None, str | None]:
        reject_unknown_params(self.code, params, ("min", "max", "message"))
        minimum, maximum = params.get("min"), params.get("max")
        if minimum is None and maximum is None:
            raise ValueError("threshold rule requires min or max")
        try:
            minimum = float(minimum) if minimum is not None else None
            maximum = float(maximum) if maximum is not None else None
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("threshold min and max must be finite numbers") from exc
        if minimum is not None:
            require_finite(minimum, "threshold min must be a finite number")
        if maximum is not None:
            require_finite(maximum, "threshold max must be a finite number")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ValueError("threshold min must be <= max")
        message = params.get("message")
        if "message" in params and (not isinstance(message, str) or not message.strip()):
            raise ValueError("threshold message must be a non-empty string")
        return minimum, maximum, message

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate the configured thresholds and optional flag message."""
        self._config(params)

    def evaluate(
        self,
        points: RulePoints,
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return below_threshold and above_threshold flags."""
        minimum, maximum, message = self._config(params)
        return evaluate_bounds(
            points,
            minimum=minimum,
            maximum=maximum,
            kind=self.code,
            severity=severity,
            messages=(
                message or "Value fell below the configured threshold",
                message or "Value exceeds the configured threshold",
            ),
        )
