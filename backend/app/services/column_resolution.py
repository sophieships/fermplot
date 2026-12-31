"""The metric and unit normalisation binds one source channel to, before it writes a mapping."""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.csv_processor import HEADER_UNIT
from app.core.digests import ARTIFACT_V1, canonical_digest, header_review_fingerprint
from app.core.profiled_table import ProfiledTableProducer
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.core.record_producers import HeaderResolution, RecordProducer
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
from app.services.metric_resolver import MetricResolver, ResolveResult
from app.services.unit_resolution import UnitResolver

logger = logging.getLogger(__name__)

PROFILE_METHOD = "profile"

_METHODS = {
    "resolved": "exact",
    "fuzzy": "fuzzy",
    "ambiguous": "fuzzy",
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
    if len(result.candidates) > 1:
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
        return mapping


def resolve_column(
    db: Session,
    producer: RecordProducer,
    metrics: MetricResolver,
    units: UnitResolver,
    column_name: str,
    unit_symbol: str | None,
    *,
    source_header: str | None = None,
) -> ColumnResolution | None:
    """Return the metric and unit normalisation binds a channel to.

    Returns:
        The resolution, or None for a code the producer resolves but the catalogue no
        longer holds, a channel normalisation skips.
    """
    label = producer.column_label(column_name)
    result = metrics.resolve(label)
    if unit_symbol == "vvm" and result.metric is not None and result.metric.code == "airflow_lpm":
        result = metrics.resolve("airflow_vvm")

    def resolve(name: str) -> HeaderResolution:
        return _header_resolution(name, result if name == label else metrics.resolve(name))

    code, status, candidates = producer.resolve_variable(column_name, resolve)
    # Only the resolver may bind a private header to a global metric.
    # A standardized review slug can collide with a global code.
    metric = None
    if status in ("resolved", "fuzzy"):
        metric = result.metric
        if metric is None or metric.code != code:
            metric = db.query(MeasurementType).filter(MeasurementType.code == code).first()
        if metric is None:
            logger.warning(
                "No metric type found for resolved code %s (column %s)", code, column_name
            )
            return None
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
