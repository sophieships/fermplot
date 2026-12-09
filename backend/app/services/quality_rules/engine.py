"""Rule dispatch for one group of measured points."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.models.domain import MeasurementType
from app.services.quality_rules.base import RuleConfig, RuleEvaluation, RulePoints
from app.services.quality_rules.registry import get_rule, validate_rule_configs


class EvaluatedFlag(RuleEvaluation):
    """An evaluated flag with the decision to mark its reading suspect."""

    removes_reading: bool


class RuleEngine:
    """Dispatch configured quality rules for one run/metric group."""

    def evaluate(
        self,
        points: RulePoints,
        metric_type: MeasurementType,
        configs: Sequence[Mapping[str, Any]] | None,
        *,
        single_value_only: bool = False,
    ) -> list[EvaluatedFlag]:
        """Evaluate configured rules for points in time order, optionally without series rules."""
        rule_configs = self._effective_configs(configs)
        results: list[EvaluatedFlag] = []
        for config in rule_configs:
            rule = get_rule(config["rule"])
            if single_value_only and not rule.implementation.single_value:
                continue
            severity = config["severity"]
            removes_reading = rule.can_remove and severity in {"warn", "error"}
            results.extend(
                {**evaluation, "removes_reading": removes_reading}
                for evaluation in rule.implementation.evaluate(
                    points, metric_type, config["params"], severity
                )
            )
        return results

    def _effective_configs(
        self,
        configs: Sequence[Mapping[str, Any]] | None,
    ) -> list[RuleConfig]:
        validated = validate_rule_configs(configs)
        return validated or [{"rule": "range", "params": {}, "severity": "warn"}]
