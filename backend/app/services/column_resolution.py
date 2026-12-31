"""The metric and unit normalisation binds one source channel to, before it writes a mapping."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from app.core.csv_processor import HEADER_UNIT
from app.core.digests import header_review_fingerprint
from app.core.profiled_table import ProfiledTableProducer
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.core.record_producers import HeaderResolution, RecordProducer
from app.models.domain import (
    ChannelIgnoreReason,
    MeasurementType,
    MetricMapping,
    UnitResolutionState,
)
from app.services.gas_flow_check import (
    GasFlowStamp,
    ProposedBinding,
    UnitOrigin,
    check_channel_binding,
    check_mapping_binding,
)
from app.services.metric_resolver import MetricResolver, ResolveResult
from app.services.unit_resolution import UnitResolver

PROFILE_METHOD = "profile"

_METHODS = {
    "resolved": "exact",
    "fuzzy": "fuzzy",
    "ambiguous": "unresolved",
    "unresolved": "unresolved",
}


def resolve_header(metrics: MetricResolver, column_name: str) -> HeaderResolution:
    """Return a header's metric or review code, status and candidate codes."""
    return _header_resolution(column_name, metrics.resolve(column_name))


def _header_resolution(column_name: str, result: ResolveResult) -> HeaderResolution:
    if result.metric is not None:
        if result.confidence < 100.0:
            return result.metric.code, "fuzzy", [metric.code for metric, _ in result.candidates]
        return result.metric.code, "resolved", None

    name = HEADER_UNIT.sub("", column_name).strip().lower()
    name = re.sub(r"[^\w\s]", "", name)
    review_code = re.sub(r"\s+", "_", name) or f"unknown_{header_review_fingerprint(column_name)}"
    if result.candidates:
        return review_code, "ambiguous", [metric.code for metric, _ in result.candidates]
    return review_code, "unresolved", None


@dataclass(frozen=True)
class ColumnResolution:
    """What a new metric mapping of one channel records.

    Attributes:
        metric: The metric the channel binds to, or None when it binds none.
        method: The mapping's resolution method.
        confidence: The metric resolver's score for the channel's label.
        candidates: The metric codes a fuzzy or ambiguous resolution weighed.
        unit_id: The unit the channel's symbol names, or the metric's default unit when
            the source gave none and the metric is not a gas flow.
        unit_state: How the unit was settled.
        unit_origin: What supplied the unit, or None when no unit binds.
        ignore_reason: Why a channel rule ignores the channel, which then binds nothing.
        gas_flow_stamp: Evidence of the check of a gas-flow binding.
    """

    metric: MeasurementType | None
    method: str
    confidence: float
    candidates: list[str] | None
    unit_id: UUID | None
    unit_state: UnitResolutionState
    unit_origin: UnitOrigin | None
    ignore_reason: ChannelIgnoreReason | None = None
    gas_flow_stamp: GasFlowStamp | None = None


def resolve_column(
    producer: RecordProducer,
    metrics: MetricResolver,
    units: UnitResolver,
    column_name: str,
    unit_symbol: str | None,
    *,
    source_header: str | None = None,
) -> ColumnResolution:
    """Apply the same checks to every reader's source label."""
    label = producer.column_label(column_name)
    result = metrics.resolve(label, unit_symbol, source_header=source_header)
    metric = result.metric
    _, status, candidates = _header_resolution(label, result)
    binding = check_channel_binding(
        ProposedBinding(metric, label, unit_symbol, None, None), units, source_header=source_header
    )
    if metric is not None and not binding.metric_bound:
        return ColumnResolution(
            None,
            "unresolved",
            0.0,
            None,
            binding.unit_id,
            binding.unit_state,
            unit_origin=binding.unit_origin,
        )
    return ColumnResolution(
        metric=metric,
        method=_METHODS[status],
        confidence=result.confidence,
        candidates=candidates or None,
        unit_id=binding.unit_id,
        unit_state=binding.unit_state,
        unit_origin=binding.unit_origin,
        gas_flow_stamp=binding.stamp,
    )


def recheck_retained_gas_flows(
    mappings: Mapping[str, MetricMapping],
    metrics: Mapping[UUID, MeasurementType],
    units: UnitResolver,
    producer: RecordProducer,
    labels: Mapping[str, str],
) -> dict[str, GasFlowStamp | None]:
    """Update kept gas bindings and return the checks for the new generation."""
    stamps = {}
    for name, mapping in mappings.items():
        if mapping.ignore_reason is not None or mapping.measurement_type_id is None:
            continue
        metric = metrics.get(mapping.measurement_type_id)
        if metric is None or (
            metric.quantity_kind not in GAS_FLOW_KINDS
            and (
                mapping.unit_resolution == UnitResolutionState.ABSENT_DEFAULT
                or not units.is_gas_unit(mapping.unit_id)
            )
        ):
            continue
        binding = check_mapping_binding(
            mapping,
            metric,
            units,
            label=labels[name],
            source_header=(
                producer.channel_header(name)
                if isinstance(producer, ProfiledTableProducer)
                else None
            ),
        )
        if not binding.metric_bound:
            mapping.measurement_type_id = None
            mapping.resolution_method = "unresolved"
            mapping.is_confirmed = False
            mapping.confidence = 0.0
            mapping.candidates_json = None
        mapping.unit_id = binding.unit_id
        mapping.unit_resolution = binding.unit_state.value
        mapping.unit_origin = binding.unit_origin
        stamps[name] = binding.stamp
    return stamps


def resolution_status(
    mappings: Mapping[str, MetricMapping], metrics: Mapping[UUID, MeasurementType]
) -> dict[str, object]:
    """Report each channel exactly once, including questions with no selected metric."""
    resolved: list[str] = []
    unresolved: list[str] = []
    ambiguous = {}
    for name, mapping in mappings.items():
        if mapping.ignore_reason is not None or (
            mapping.is_confirmed and mapping.measurement_type_id is None
        ):
            continue
        metric = metrics.get(mapping.measurement_type_id) if mapping.measurement_type_id else None
        if mapping.candidates_json and (metric is None or mapping.resolution_method == "fuzzy"):
            unit = mapping.unit_symbol_raw
            label = f"{name} [{unit}]" if unit is not None and unit not in name else name
            ambiguous[label] = {
                "selected": metric.code if metric is not None else "",
                "candidates": mapping.candidates_json,
            }
        elif metric is None:
            unresolved.append(name)
        else:
            resolved.append(name)
    return {"resolved": resolved, "ambiguous": ambiguous, "unresolved": unresolved}
