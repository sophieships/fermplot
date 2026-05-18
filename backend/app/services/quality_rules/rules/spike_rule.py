"""Spike detection quality rule."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from statistics import mean, pstdev
from typing import Any

from app.core.quality import build_validation_flag
from app.models.domain import MeasurementNormalized, MeasurementType
from app.services.quality_rules.base import RuleEvaluation


class SpikeRule:
    """Flag values far from the prior rolling window."""

    code = "spike"

    def evaluate(
        self,
        rows: Sequence[MeasurementNormalized],
        metric_type: MeasurementType,
        params: Mapping[str, Any],
        severity: str,
    ) -> list[RuleEvaluation]:
        """Return spike flags."""
        window = int(params.get("window", 5))
        threshold_sigma = float(params.get("threshold_sigma", 4.0))
        numeric_rows = [row for row in rows if row.value_numeric is not None]
        results: list[RuleEvaluation] = []
        for idx, row in enumerate(numeric_rows):
            if idx < window:
                continue
            prior_values = [r.value_numeric for r in numeric_rows[idx - window : idx]]
            prior = [float(value) for value in prior_values if value is not None]
            sigma = pstdev(prior)
            if sigma == 0:
                continue
            expected = mean(prior)
            delta = abs(float(row.value_numeric) - expected)
            if delta > threshold_sigma * sigma:
                results.append(
                    {
                        "row": row,
                        "flag": build_validation_flag(
                            rule=self.code,
                            severity=severity,
                            message="Value deviates from the prior rolling window",
                            params={
                                "value": row.value_numeric,
                                "rolling_mean": expected,
                                "rolling_stddev": sigma,
                                "window": window,
                                "threshold_sigma": threshold_sigma,
                            },
                        ),
                    }
                )
        return results
