"""Quality-rule registry and config validation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.quality import VALIDATION_FLAG_SEVERITIES
from app.services.quality_rules.base import RuleConfig, RuleProtocol
from app.services.quality_rules.rules.flatline_rule import FlatlineRule
from app.services.quality_rules.rules.impossible_rule import ImpossibleRule
from app.services.quality_rules.rules.range_rule import RangeRule
from app.services.quality_rules.rules.spike_rule import SpikeRule
from app.services.quality_rules.rules.threshold_rule import ThresholdRule
from app.services.quality_rules.rules.warmup_rule import WarmupRule


@dataclass(frozen=True)
class RegisteredRule:
    """A quality rule and its policy for changing reading quality."""

    implementation: RuleProtocol
    can_remove: bool
    reason: str


_RULES = {
    entry.implementation.code: entry
    for entry in (
        RegisteredRule(RangeRule(), True, "The value falls outside the metric's physical range."),
        RegisteredRule(ImpossibleRule(), True, "The value crosses an explicit hard limit."),
        RegisteredRule(FlatlineRule(), False, "A stable process can hold its setpoint."),
        RegisteredRule(SpikeRule(), False, "A real process change can produce a sharp excursion."),
        RegisteredRule(WarmupRule(), False, "Startup conditions can differ from steady state."),
        RegisteredRule(
            ThresholdRule(),
            False,
            "A configured threshold marks a value worth checking; it is not a physical limit.",
        ),
    )
}


def get_rule(code: str) -> RegisteredRule:
    """Return a registered rule by code."""
    try:
        return _RULES[code]
    except KeyError as exc:
        raise ValueError(f"Unknown quality rule: {code}") from exc


def validate_rule_configs(configs: Sequence[Mapping[str, Any]] | None) -> list[RuleConfig]:
    """Validate persisted/API rule configs."""
    if configs is None:
        return []
    if isinstance(configs, (str, bytes)):
        raise ValueError("quality_rules must be a list")

    validated: list[RuleConfig] = []
    for config in configs:
        if not isinstance(config, Mapping):
            raise ValueError("quality_rules entries must be objects")
        rule = config.get("rule")
        if not isinstance(rule, str) or not rule:
            raise ValueError("quality_rules[].rule must be a non-empty string")
        rule_impl = get_rule(rule).implementation
        params = config.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("quality_rules[].params must be an object")
        rule_impl.validate_config(params)
        severity = config.get("severity", "info")
        if severity not in VALIDATION_FLAG_SEVERITIES:
            allowed = ", ".join(VALIDATION_FLAG_SEVERITIES)
            raise ValueError(f"quality_rules[].severity must be one of: {allowed}")
        validated.append({"rule": rule, "params": params, "severity": severity})
    return validated
