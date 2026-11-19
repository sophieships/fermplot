"""Rule dispatch for one group of measured points."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.models.domain import MeasurementType
from app.services.quality_rules.base import RuleConfig, RuleEvaluation, RulePoints
from app.services.quality_rules.registry import get_rule, validate_rule_configs


class RuleEngine:
    """Dispatch configured quality rules for one run/metric group."""

    def evaluate(
        self,
        points: RulePoints,
        metric_type: MeasurementType,
        configs: Sequence[Mapping[str, Any]] | None,
    ) -> list[RuleEvaluation]:
        """Evaluate all configured rules for points in time order."""
        rule_configs = self._effective_configs(configs)
        results: list[RuleEvaluation] = []
        for config in rule_configs:
            rule = get_rule(config["rule"])
            results.extend(
                rule.evaluate(
                    points,
                    metric_type,
                    config.get("params", {}),
                    config.get("severity", "warn"),
                )
            )
        return results

    def _effective_configs(
        self,
        configs: Sequence[Mapping[str, Any]] | None,
    ) -> list[RuleConfig]:
        validated = validate_rule_configs(configs)
        return validated or [{"rule": "range", "params": {}, "severity": "warn"}]
