"""Spike detection quality rule."""

from __future__ import annotations

from collections.abc import Mapping
from statistics import mean, pstdev
from typing import Any

from app.core.quality import build_validation_flag
from app.models.domain import MeasurementType
from app.services.quality_rules.base import (
    RuleEvaluation,
    RulePoints,
    reject_unknown_params,
    require_finite,
)


class SpikeRule:
    """Flag values far from the prior rolling window.

    A value is a spike when its distance from the rolling mean exceeds
    ``threshold_sigma`` rolling standard deviations and reaches ``min_delta``. On a
    constant window the deviation is 0, so any non-zero distance passes the first test
    and ``min_delta`` alone decides; a quantised channel needs ``min_delta`` of at least
    a few quanta.

    ``min_delta`` (metric units, default 0) also requires the jump from the rolling mean
    to reach an absolute size, so sensor ripple on a very smooth trace is not a spike.
    ``require_return`` (default false) also requires the next point to fall back nearer
    the rolling mean than the flagged value, so a level shift is not a spike.
    """

    code = "spike"
    single_value = False
    _SUPPORTED_PARAMS = ("window", "threshold_sigma", "min_delta", "require_return")

    def validate_config(self, params: Mapping[str, Any]) -> None:
        """Validate spike detection parameters."""
        reject_unknown_params(self.code, params, self._SUPPORTED_PARAMS)
        window = params.get("window", 5)
        if isinstance(window, bool):
            raise ValueError("spike.window must be a positive integer")
        if isinstance(window, float):
            require_finite(window, "spike.window must be a positive integer")
        try:
            window_value = int(window)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("spike.window must be a positive integer") from exc
        if window_value <= 0 or window_value != window:
            raise ValueError("spike.window must be a positive integer")

        try:
            threshold_sigma = float(params.get("threshold_sigma", 4.0))
        except (TypeError, ValueError) as exc:
            raise ValueError("spike.threshold_sigma must be positive") from exc
        require_finite(threshold_sigma, "spike.threshold_sigma must be positive")
        if threshold_sigma <= 0:
            raise ValueError("spike.threshold_sigma must be positive")

        try:
            min_delta = float(params.get("min_delta", 0.0))
        except (TypeError, ValueError) as exc:
            raise ValueError("spike.min_delta must be >= 0") from exc
        require_finite(min_delta, "spike.min_delta must be >= 0")
        if min_delta < 0:
            raise ValueError("spike.min_delta must be >= 0")

        if not isinstance(params.get("require_return", False), bool):
            raise ValueError("spike.require_return must be true or false")

    def evaluate(
        self,
        points: RulePoints,
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return spike flags."""
        self.validate_config(params)
        window = int(params.get("window", 5))
        threshold_sigma = float(params.get("threshold_sigma", 4.0))
        min_delta = float(params.get("min_delta", 0.0))
        require_return = params.get("require_return", False)
        positions = points.with_value()
        all_values = points.value.tolist()
        values = [all_values[point] for point in positions]
        results: list[RuleEvaluation] = []
        stop = len(values) - 1 if require_return else len(values)
        for idx in range(window, stop):
            value = values[idx]
            # A return closer to the mean than to the spike must cover more than
            # half the spike's distance from the mean.
            if require_return and 2 * abs(values[idx + 1] - value) < min_delta:
                continue
            prior = values[idx - window : idx]
            expected = mean(prior)
            delta = abs(value - expected)
            if delta < min_delta:
                continue
            if require_return:
                following = values[idx + 1]
                if abs(following - expected) >= abs(following - value):
                    continue
            sigma = pstdev(prior)
            if delta <= threshold_sigma * sigma:
                continue
            results.append(
                {
                    "point": positions[idx],
                    "flag": build_validation_flag(
                        rule=self.code,
                        severity=severity,
                        message="Value deviates from the prior rolling window",
                        params={
                            "value": value,
                            "rolling_mean": expected,
                            "rolling_stddev": sigma,
                            "window": window,
                            "threshold_sigma": threshold_sigma,
                            "min_delta": min_delta,
                            "require_return": require_return,
                        },
                    ),
                }
            )
        return results
