"""Quality-rule registry and config validation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.core.quality import VALIDATION_FLAG_SEVERITIES
from app.services.quality_rules.base import RuleConfig, RuleProtocol
from app.services.quality_rules.rules.flatline_rule import FlatlineRule
from app.services.quality_rules.rules.impossible_rule import ImpossibleRule
from app.services.quality_rules.rules.range_rule import RangeRule
from app.services.quality_rules.rules.spike_rule import SpikeRule
from app.services.quality_rules.rules.warmup_rule import WarmupRule

_RULES: dict[str, RuleProtocol] = {
    rule.code: rule
    for rule in [RangeRule(), SpikeRule(), FlatlineRule(), WarmupRule(), ImpossibleRule()]
}


def get_rule(code: str) -> RuleProtocol:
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
        rule_impl = get_rule(rule)
        params = config.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("quality_rules[].params must be an object")
        rule_impl.validate_config(params)
        severity = config.get("severity", "warn")
        if severity not in VALIDATION_FLAG_SEVERITIES:
            allowed = ", ".join(VALIDATION_FLAG_SEVERITIES)
            raise ValueError(f"quality_rules[].severity must be one of: {allowed}")
        validated.append({"rule": rule, "params": params, "severity": severity})
    return validated
