"""The metric and unit normalisation binds one source channel to, before it writes a mapping."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.csv_processor import HEADER_UNIT
from app.core.digests import ARTIFACT_V1, canonical_digest, header_review_fingerprint
from app.core.gas_references import ADMITTED_MOLAR_FLOW_SYMBOLS, is_gas_volume_rate
from app.core.layout_profile import header_parts as profile_header_parts
from app.core.layout_profile import trailing_unit
from app.core.profiled_table import ProfiledTableProducer
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.core.record_producers import HeaderResolution, RecordProducer, header_parts
from app.models.domain import (
    ChannelIgnoreReason,
    DataSource,
    IngestionJob,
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
from app.services.metric_resolver import MetricResolver, ResolveResult, direct_heading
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
    binding_refused: bool = False

    def mapping(
        self,
        data_source_id: str,
        col_name: str,
        unit_raw: str | None,
        layout_key: str,
        choice: MetricMapping | None,
        prior: str | None,
    ) -> MetricMapping:
        """Reuse a saved layout choice only for an unresolved, permitted binding."""
        mapping = MetricMapping(
            id=uuid4(),
            data_source_id=data_source_id,
            column_name=col_name,
            column_layout=None if self.binding_refused else layout_key,
            measurement_type_id=self.metric.id if self.metric is not None else None,
            unit_id=self.unit_id,
            unit_origin=self.unit_origin,
            unit_resolution=self.unit_state.value,
            unit_symbol_raw=unit_raw,
            resolution_method=self.method,
            confidence=self.confidence,
            candidates_json=self.candidates,
            is_confirmed=False,
            ignore_reason=self.ignore_reason,
        )
        if (
            choice is not None
            and self.metric is None
            and self.method == "unresolved"
            and not self.binding_refused
            and self.ignore_reason is None
            and choice.unit_symbol_raw == unit_raw
        ):
            mapping.measurement_type_id = choice.measurement_type_id
            mapping.unit_id = choice.unit_id
            mapping.unit_origin = "mapping"
            mapping.unit_resolution = UnitResolutionState.RESOLVED.value
            mapping.resolution_method = "manual"
            mapping.is_confirmed = True
        elif self.metric is None and prior is not None and not self.binding_refused:
            mapping.candidates_json = list(dict.fromkeys([prior, *(self.candidates or [])]))
        return mapping


def colliding_columns(codes: Mapping[str, str], label: Callable[[str], str] = str) -> set[str]:
    """Keep only a unique unqualified reading when several channels name one metric."""
    groups: dict[str, set[str]] = {}
    for name, code in codes.items():
        groups.setdefault(code, set()).add(name)
    disputed = set()
    for names in groups.values():
        if len(names) > 1:
            direct = {name for name in names if direct_heading(label(name))}
            disputed.update(names - direct if len(direct) == 1 else names)
    return disputed


def review_collisions(
    bindings: dict[str, ColumnResolution | None],
    producer: RecordProducer,
    retained: set[UUID] | None = None,
) -> None:
    """A confirmed or profile binding owns its metric even on reprocessing."""
    reserved = set(retained or ())
    automatic = {}
    for name, bound in bindings.items():
        if bound is not None and bound.metric is not None:
            if bound.method == PROFILE_METHOD:
                reserved.add(bound.metric.id)
            else:
                automatic[name] = bound.metric
    disputed = colliding_columns({k: m.code for k, m in automatic.items()}, producer.column_label)
    for name, metric in automatic.items():
        if name not in disputed and metric.id not in reserved:
            continue
        bound = bindings[name]
        assert bound is not None
        if bound.unit_state == UnitResolutionState.ABSENT_DEFAULT:
            bound = replace(
                bound, unit_id=None, unit_origin=None, unit_state=UnitResolutionState.ABSENT
            )
        bindings[name] = replace(
            bound, metric=None, method="unresolved", candidates=[metric.code], gas_flow_stamp=None
        )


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
    name = profile_header_parts(label)[0] if isinstance(producer, ProfiledTableProducer) else label
    header = None if source_header == label else source_header
    if header is not None:
        # In a mixed long table the tag has its own unit. The gas check below
        # still enforces the shared reference and setpoint on flow channels.
        title, parts = header_parts(header)
        if not parts:
            # A long table can name the same measurement twice, e.g. tag OD under OD 600.
            shared = metrics.resolve(header, unit_symbol).metric
            if shared is not None and metrics.resolve(name, unit_symbol).metric is shared:
                header = None
        elif (
            unit_symbol is not None
            and len(parts) == 1
            and parts[0] == trailing_unit(header)
            and is_gas_volume_rate(parts[0])
        ):
            header = title
            if title.casefold() == "flow setpoint" and parts[0] in ADMITTED_MOLAR_FLOW_SYMBOLS:
                header = None
    result = metrics.resolve(name, unit_symbol, source_header=header)
    if unit_symbol == "vvm" and result.metric is not None and result.metric.code == "airflow_lpm":
        result = metrics.resolve("airflow_vvm", unit_symbol)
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
            binding_refused=True,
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


def mapped_metrics(
    db: Session, mappings: Mapping[str, MetricMapping]
) -> dict[UUID, MeasurementType]:
    ids = {m.measurement_type_id for m in mappings.values() if m.measurement_type_id is not None}
    if not ids:
        return {}
    return {
        metric.id: metric
        for metric in db.scalars(select(MeasurementType).where(MeasurementType.id.in_(ids)))
    }


def recheck_retained_gas_flows(
    mappings: Mapping[str, MetricMapping],
    metrics: Mapping[UUID, MeasurementType],
    units: UnitResolver,
    producer: RecordProducer,
    labels: Mapping[str, str],
    refused: set[str],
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
            refused.add(name)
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


def reusable_layout_mappings(
    db: Session, data_source: DataSource, job: IngestionJob, column_units: Mapping[str, str | None]
) -> tuple[dict[str, str], dict[str, MetricMapping | None]]:
    """Return each column's layout key and the workspace's unambiguous confirmed choices."""
    layout = canonical_digest(
        [
            data_source.parser_version,
            data_source.layout_fingerprint,
            (job.step_details or {}).get("parse", {}).get("original_columns"),
            column_units,
        ],
        ARTIFACT_V1,
    )
    keys = {name: canonical_digest([layout, name], ARTIFACT_V1) for name in column_units}
    choices = db.scalars(
        select(MetricMapping)
        .join(DataSource, DataSource.id == MetricMapping.data_source_id)
        .join(MeasurementType, MeasurementType.id == MetricMapping.measurement_type_id)
        .where(
            DataSource.workspace_id == data_source.workspace_id,
            DataSource.removed_at.is_(None),
            MetricMapping.column_layout.in_(list(keys.values())),
            MetricMapping.reuse_layout,
            MetricMapping.is_confirmed,
            MeasurementType.is_active,
        )
    )
    by_layout: dict[str, MetricMapping | None] = {}
    for choice in choices:
        if choice.column_layout is not None:
            by_layout[choice.column_layout] = None if choice.column_layout in by_layout else choice
    return keys, by_layout
