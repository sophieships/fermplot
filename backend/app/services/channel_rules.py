"""Channel rules: pinning them to the catalogue, finding stale pins, binding a channel by one."""

import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import UTF8_COMPACT, canonical_digest
from app.core.layout_profile.executor import UNIT_RAW_LIMIT
from app.core.layout_profile.refusal import LAYOUT_UNIT_CONFLICT, LayoutRefusal, echo
from app.core.record_producers import RecordProducer
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    MeasurementType,
    MetricMapping,
    SourceProfileRevision,
    Unit,
    UnitResolutionState,
)
from app.schemas.channel_rules import ChannelRules, IgnoreRule, MetricRule
from app.services.column_resolution import PROFILE_METHOD, ColumnResolution, resolve_column
from app.services.metric_resolver import MetricResolver
from app.services.scientific_catalog import metric_row_fingerprints, unit_tree_fingerprints
from app.services.unit_resolution import UnitResolution, UnitResolver

RULES_STALE = "source_profile_rules_stale"
RULE_INVALID = "channel_rule_invalid"

Rules = Mapping[str, MetricRule | IgnoreRule]

_RULES: TypeAdapter[dict[str, MetricRule | IgnoreRule]] = TypeAdapter(ChannelRules)


def rules_document(rules: Rules) -> dict[str, dict[str, Any]]:
    """Return the rules as the JSON a revision body and a preview digest hold."""
    return {name: rule.model_dump(mode="json", exclude_none=True) for name, rule in rules.items()}


def rules_digest(rules: Rules) -> str:
    """Return the digest of the rules' canonical JSON, as a request states them."""
    return canonical_digest(rules_document(rules), UTF8_COMPACT)


def revision_rules(revision: SourceProfileRevision) -> dict[str, MetricRule | IgnoreRule]:
    """Return the channel rules a revision's body holds, none for a body with only a layout."""
    return _RULES.validate_python(json.loads(revision.body).get("channels", {}))


def pinned_rules(db: Session, revision_id: UUID | None) -> dict[str, MetricRule | IgnoreRule]:
    """Return the channel rules of the revision a source pins, none for an unprofiled source."""
    if revision_id is None:
        return {}
    return revision_rules(db.get_one(SourceProfileRevision, revision_id))


def _metric_rules(rules: Rules) -> dict[str, MetricRule]:
    return {name: rule for name, rule in rules.items() if isinstance(rule, MetricRule)}


def pin_rules(db: Session, rules: Rules) -> dict[str, MetricRule | IgnoreRule]:
    """Fill each metric rule's missing fingerprints from the catalogue as it stands.

    Raises:
        Refusal: ``422 channel_rule_invalid`` with the channel and the field, for a rule
            naming a metric that is not active or a unit the catalogue does not hold.
    """
    metric_rules = _metric_rules(rules)
    if not metric_rules:
        return dict(rules)
    metrics, units = metric_row_fingerprints(db), unit_tree_fingerprints(db)
    active = {
        str(metric_id)
        for metric_id in db.scalars(
            select(MeasurementType.id).where(MeasurementType.is_active.is_(True))
        )
    }
    pinned: dict[str, MetricRule | IgnoreRule] = dict(rules)
    for name, rule in metric_rules.items():
        metric_id, unit_id = str(rule.metric_id), str(rule.unit_id)
        if metric_id not in active:
            raise Refusal(RefusalKind.INVALID, RULE_INVALID, channel=name, field="metric_id")
        if unit_id not in units:
            raise Refusal(RefusalKind.INVALID, RULE_INVALID, channel=name, field="unit_id")
        pinned[name] = rule.model_copy(
            update={
                "metric_fingerprint": rule.metric_fingerprint or metrics[metric_id],
                "unit_fingerprint": rule.unit_fingerprint or units[unit_id],
            }
        )
    return pinned


def stale_rules(db: Session, rules: Rules) -> list[dict[str, Any]]:
    """List each metric rule whose metric row or unit tree is no longer the one it pins."""
    metric_rules = _metric_rules(rules)
    if not metric_rules:
        return []
    metrics, units = metric_row_fingerprints(db), unit_tree_fingerprints(db)
    stale = []
    for name, rule in sorted(metric_rules.items()):
        changed = [
            part
            for part, pinned, current in (
                ("metric", rule.metric_fingerprint, metrics.get(str(rule.metric_id))),
                ("unit", rule.unit_fingerprint, units.get(str(rule.unit_id))),
            )
            if pinned != current
        ]
        if changed:
            stale.append(
                {
                    "channel": name,
                    "metric_id": str(rule.metric_id),
                    "unit_id": str(rule.unit_id),
                    "stale": changed,
                }
            )
    return stale


def refuse_stale(db: Session, rules: Rules) -> None:
    """Refuse rules with a stale pin; a stale rule never falls back to the resolver.

    Raises:
        Refusal: ``409 source_profile_rules_stale`` listing each stale rule by channel.
    """
    stale = stale_rules(db, rules)
    if stale:
        raise Refusal(RefusalKind.CONFLICT, RULES_STALE, rules=stale)


def bind_channel(
    db: Session,
    rules: Rules,
    producer: RecordProducer,
    metrics: MetricResolver,
    units: UnitResolver,
    column_name: str,
    unit_symbol: str | None,
) -> ColumnResolution | None:
    """Return the binding the channel's rule gives it, else the resolver's.

    The caller has refused stale rules, so every rule's metric and unit are in the catalogue.

    Raises:
        LayoutRefusal: ``layout_unit_conflict`` for a metric rule whose channel states a unit
            that does not resolve to the rule's unit.
    """
    rule = rules.get(column_name)
    if rule is None:
        return resolve_column(db, producer, metrics, units, column_name, unit_symbol)
    if isinstance(rule, IgnoreRule):
        return ColumnResolution(
            metric=None,
            method=PROFILE_METHOD,
            confidence=0.0,
            candidates=None,
            unit_id=None,
            unit_state=UnitResolutionState.ABSENT,
            ignore_reason=rule.reason,
        )
    metric = db.get_one(MeasurementType, rule.metric_id)
    stated = units.resolve(unit_symbol)
    # A stored unit is cut at UNIT_RAW_LIMIT, so a symbol that long may hide another unit.
    known = stated.unit if len(unit_symbol or "") < UNIT_RAW_LIMIT else None
    if stated.state is not UnitResolutionState.ABSENT and (
        known is None or known.id != rule.unit_id
    ):
        raise _unit_conflict(column_name, stated, known, metric, db.get_one(Unit, rule.unit_id))
    return ColumnResolution(
        metric=metric,
        method=PROFILE_METHOD,
        confidence=100.0,
        candidates=None,
        unit_id=rule.unit_id,
        unit_state=UnitResolutionState.RESOLVED,
    )


def _unit_conflict(
    column_name: str,
    stated: UnitResolution,
    known: Unit | None,
    metric: MeasurementType,
    declared: Unit,
) -> LayoutRefusal:
    found = (
        "differs from"
        if known is not None
        else "is not in the unit catalog, so it cannot be matched to"
    )
    rule = f"{found} {declared.symbol!r}, the unit its channel rule declares for {metric.code}"
    symbol = echo(str(stated.supplied_symbol))
    return LayoutRefusal(
        LAYOUT_UNIT_CONFLICT,
        f"Column {echo(column_name)!r}: unit {symbol!r} {rule}",
        {
            "column": echo(column_name),
            "field": "unit",
            "value": symbol,
            "rule": rule,
            "metric": metric.code,
            "declared_unit": declared.symbol,
        },
    )


def rule_binds_as(rule: MetricRule | IgnoreRule | None, mapping: MetricMapping) -> bool:
    """Return whether the rule binds the mapping's channel to the mapping's metric and unit."""
    if isinstance(rule, IgnoreRule):
        return mapping.ignore_reason == rule.reason
    if isinstance(rule, MetricRule):
        return (mapping.measurement_type_id, mapping.unit_id) == (rule.metric_id, rule.unit_id)
    return False
