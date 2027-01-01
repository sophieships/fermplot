"""Channel rules: pinning them to the catalogue, finding stale pins, binding a channel by one."""

import json
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import UTF8_COMPACT, canonical_digest
from app.core.layout_profile import (
    CHANNEL_RULE_SETPOINT_MISMATCH,
    LAYOUT_UNIT_CONFLICT,
    LayoutRefusal,
    echo,
)
from app.core.profiled_table import PARSER_VERSION as TABLE_VERSION
from app.core.profiled_table import ProfiledTableProducer
from app.core.record_producers import RecordProducer, header_unit
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    DataSource,
    MeasurementType,
    MetricMapping,
    SourceProfileRevision,
    Unit,
    UnitResolutionState,
)
from app.schemas.channel_rules import ChannelRules, IgnoreRule, MetricRule
from app.services.column_resolution import PROFILE_METHOD, ColumnResolution, resolve_column
from app.services.gas_flow_check import GasProblem, ProposedBinding, check_channel_binding
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.metric_resolver import MetricResolver
from app.services.scientific_catalog import metric_row_fingerprints, unit_tree_fingerprints
from app.services.unit_resolution import UnitResolution, UnitResolver, load_unit_resolver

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


def pinned_rules(db: Session, source: DataSource) -> dict[str, MetricRule | IgnoreRule]:
    """Read approved revision rules or the reviewed pins of a specified-schema upload."""
    if source.channel_rules_revision_id is not None:
        return revision_rules(db.get_one(SourceProfileRevision, source.channel_rules_revision_id))
    if source.parser_version == TABLE_VERSION and source.interpretation_options is not None:
        schema = json.loads(source.interpretation_options).get("specified_schema")
        if schema is not None:
            return _RULES.validate_python(schema["channels"])
    return {}


def _metric_rules(rules: Rules) -> dict[str, MetricRule]:
    return {name: rule for name, rule in rules.items() if isinstance(rule, MetricRule)}


def _catalog_fingerprints(db: Session) -> tuple[dict[str, str], dict[str, str]]:
    return metric_row_fingerprints(db), unit_tree_fingerprints(db)


def rule_binding_problem(
    channel: str, metric: MeasurementType, unit: Unit | None, units: UnitResolver
) -> GasProblem | None:
    """Check a rule's metric and unit before comparing them with a file's unit text."""
    return check_channel_binding(
        ProposedBinding(metric, channel, None, unit, "profile"), units
    ).problem


def pin_rules(
    db: Session, rules: Rules, *, for_proposal: bool = False
) -> dict[str, MetricRule | IgnoreRule]:
    """Fill each metric rule's missing fingerprints from the catalogue as it stands.

    A proposal validates the rule itself. Preview binds the file's channels to show refusals
    alongside their readings.

    Raises:
        Refusal: ``422 channel_rule_invalid`` with the channel and the field for a rule
            naming an inactive metric or missing unit, or a proposal with an invalid flow rule.
    """
    metric_rules = _metric_rules(rules)
    if not metric_rules:
        return dict(rules)
    metric_pins, unit_pins = _catalog_fingerprints(db)
    active = {
        metric.id: metric
        for metric in db.scalars(select(MeasurementType).where(MeasurementType.is_active.is_(True)))
    }
    units = load_unit_resolver(db) if for_proposal else None
    pinned: dict[str, MetricRule | IgnoreRule] = dict(rules)
    for name, rule in metric_rules.items():
        metric_id = str(rule.metric_id)
        unit_id = str(rule.unit_id) if rule.unit_id is not None else None
        metric = active.get(rule.metric_id)
        if metric is None:
            raise Refusal(RefusalKind.INVALID, RULE_INVALID, channel=name, field="metric_id")
        if unit_id is not None and unit_id not in unit_pins:
            raise Refusal(RefusalKind.INVALID, RULE_INVALID, channel=name, field="unit_id")
        if units is not None:
            problem = rule_binding_problem(name, metric, units.by_id(rule.unit_id), units)
            if problem is not None:
                field = (
                    "metric_id"
                    if problem == GasProblem.SETPOINT_NEEDS_SETPOINT_METRIC
                    else "unit_id"
                )
                raise Refusal(
                    RefusalKind.INVALID,
                    RULE_INVALID,
                    channel=name,
                    field=field,
                    reason=problem.value,
                )
        pinned[name] = rule.model_copy(
            update={
                "metric_fingerprint": rule.metric_fingerprint or metric_pins[metric_id],
                "unit_fingerprint": None
                if unit_id is None
                else rule.unit_fingerprint or unit_pins[unit_id],
            }
        )
    return pinned


def _stale_metric_rules(
    metric_rules: Mapping[str, MetricRule], metrics: Mapping[str, str], units: Mapping[str, str]
) -> list[dict[str, Any]]:
    stale = []
    for name, rule in sorted(metric_rules.items()):
        unit_id = None if rule.unit_id is None else str(rule.unit_id)
        pins = [("metric", rule.metric_fingerprint, metrics.get(str(rule.metric_id)))]
        if unit_id is not None:
            pins.append(("unit", rule.unit_fingerprint, units.get(unit_id)))
        changed = [part for part, pinned, current in pins if pinned != current]
        if changed:
            stale.append(
                {
                    "channel": name,
                    "metric_id": str(rule.metric_id),
                    "unit_id": unit_id,
                    "stale": changed,
                }
            )
    return stale


def stale_rules(db: Session, rules: Rules) -> list[dict[str, Any]]:
    """List each metric rule whose metric row or unit tree is no longer the one it pins.

    A rule that names no unit can be stale only in its metric, and lists a null ``unit_id``.
    """
    metric_rules = _metric_rules(rules)
    if not metric_rules:
        return []
    return _stale_metric_rules(metric_rules, *_catalog_fingerprints(db))


def stale_rules_by_revision(
    db: Session, revisions: Iterable[SourceProfileRevision]
) -> dict[UUID, list[dict[str, Any]]]:
    """Return the stale rules keyed by revision, using one set of catalog fingerprints."""
    rules_by_revision = {
        revision.id: _metric_rules(revision_rules(revision)) for revision in revisions
    }
    if not any(rules_by_revision.values()):
        return {}
    metrics, units = _catalog_fingerprints(db)
    stale = {}
    for revision_id, rules in rules_by_revision.items():
        changed = _stale_metric_rules(rules, metrics, units)
        if changed:
            stale[revision_id] = changed
    return stale


def refuse_stale(db: Session, rules: Rules) -> None:
    """Refuse rules with a stale pin; a stale rule never falls back to the resolver.

    Raises:
        Refusal: ``409 source_profile_rules_stale`` listing each stale rule by channel.
    """
    stale = stale_rules(db, rules)
    if stale:
        raise Refusal(RefusalKind.CONFLICT, RULES_STALE, rules=stale)


def previous_answers(
    db: Session, source: DataSource, columns: list[str]
) -> dict[tuple[str, str | None], str]:
    """Offer a confirmed choice only for the same plain CSV channel in this workspace."""
    rows = db.execute(
        select(MetricMapping.column_name, MetricMapping.unit_symbol_raw, MeasurementType.code)
        .join(DataSource, DataSource.id == MetricMapping.data_source_id)
        .join(MeasurementType, MeasurementType.id == MetricMapping.measurement_type_id)
        .where(
            DataSource.workspace_id == source.workspace_id,
            DataSource.removed_at.is_(None),
            DataSource.parser_version == source.parser_version,
            DataSource.id != source.id,
            MetricMapping.column_name.in_(columns),
            MetricMapping.is_confirmed.is_(True),
            MetricMapping.resolution_method == "manual",
            MeasurementType.is_active.is_(True),
        )
        .order_by(MetricMapping.updated_at, MetricMapping.id)
    )
    return {(name, unit): code for name, unit, code in rows}


def profile_unit(
    producer: ProfiledTableProducer, rules: Rules, name: str, raw: str | None
) -> str | None:
    """Infer a missing unit only when the layout leaves it open.

    A confirmed metric and unit can disambiguate annotations in a label. Actual
    unit cells and gas references in the value header still constrain that choice.
    """
    rule = rules.get(name)
    if raw is None and not (isinstance(rule, MetricRule) and rule.unit_id is not None):
        raw = header_unit(name)
    return producer.binding_unit(name, raw)


def bind_channel(
    db: Session,
    rules: Rules,
    producer: RecordProducer,
    metrics: MetricResolver,
    units: UnitResolver,
    column_name: str,
    unit_symbol: str | None,
    *,
    source_header: str | None = None,
) -> ColumnResolution | None:
    """Return the binding the channel's rule gives it, else the resolver's.

    The caller has refused stale rules, so every rule's metric and unit are in the catalogue.
    A rule that names no unit binds its metric in the unit the channel states.

    Raises:
        LayoutRefusal: When a rule uses a measured flow metric for a setpoint, or its unit
            cannot bind the channel.
    """
    rule = rules.get(column_name)
    if rule is None:
        return resolve_column(
            producer, metrics, units, column_name, unit_symbol, source_header=source_header
        )
    if isinstance(rule, IgnoreRule):
        return ColumnResolution(
            metric=None,
            method=PROFILE_METHOD,
            confidence=0.0,
            candidates=None,
            unit_id=None,
            unit_state=UnitResolutionState.ABSENT,
            unit_origin=None,
            ignore_reason=rule.reason,
        )
    metric = db.get_one(MeasurementType, rule.metric_id)
    declared = db.get_one(Unit, rule.unit_id) if rule.unit_id is not None else None
    proposed = ProposedBinding(
        metric, producer.column_label(column_name), unit_symbol, declared, "profile"
    )
    checked = check_channel_binding(proposed, units, source_header=source_header)
    if not checked.metric_bound:
        context = {"column": echo(column_name), "metric": metric.code}
        raise LayoutRefusal(
            CHANNEL_RULE_SETPOINT_MISMATCH,
            safe_failure_message(CHANNEL_RULE_SETPOINT_MISMATCH, context),
            context,
        )
    if checked.problem is not None and declared is not None:
        raise _unit_conflict(
            column_name,
            units.resolve_stated(checked.conflicting_symbol or unit_symbol),
            metric,
            declared,
            checked.problem,
        )
    return ColumnResolution(
        metric=metric,
        method=PROFILE_METHOD,
        confidence=100.0,
        candidates=None,
        unit_id=checked.unit_id,
        unit_state=checked.unit_state,
        unit_origin=checked.unit_origin,
        gas_flow_stamp=checked.stamp,
    )


def _unit_conflict(
    column_name: str,
    stated: UnitResolution,
    metric: MeasurementType,
    declared: Unit,
    problem: GasProblem,
) -> LayoutRefusal:
    context = {
        "column": echo(column_name),
        "field": "unit",
        "metric": metric.code,
        "declared_unit": declared.symbol,
    }
    if stated.state is not UnitResolutionState.ABSENT and stated.supplied_symbol is not None:
        context["value"] = echo(stated.supplied_symbol)
    if problem == GasProblem.CHOSEN_UNIT_NOT_MOLAR_FLOW:
        context["reason"] = problem.value
    else:
        found = (
            "differs from"
            if stated.unit is not None
            else "is not in the unit catalog, so it cannot be matched to"
        )
        context["rule"] = (
            f"{found} {declared.symbol!r}, the unit its channel rule declares for {metric.code}"
        )
    return LayoutRefusal(
        LAYOUT_UNIT_CONFLICT, safe_failure_message(LAYOUT_UNIT_CONFLICT, context), context
    )


def rule_binds_as(
    rule: MetricRule | IgnoreRule | None,
    mapping: MetricMapping,
    metric: MeasurementType | None,
    units: UnitResolver | None,
    *,
    source_header: str | None = None,
) -> bool:
    """Return whether the rule reproduces the mapping's metric and unit decision."""
    if isinstance(rule, IgnoreRule):
        return mapping.ignore_reason == rule.reason
    if not isinstance(rule, MetricRule) or metric is None or metric.id != rule.metric_id:
        return False
    assert units is not None
    declared = units.by_id(rule.unit_id)
    if rule.unit_id is not None and declared is None:
        return False
    bound = check_channel_binding(
        ProposedBinding(metric, mapping.column_name, mapping.unit_symbol_raw, declared, "profile"),
        units,
        source_header=source_header,
    )
    return (
        bound.metric_bound
        and bound.problem is None
        and (bound.unit_id, bound.unit_state, bound.unit_origin)
        == (mapping.unit_id, mapping.unit_resolution, mapping.unit_origin)
    )
