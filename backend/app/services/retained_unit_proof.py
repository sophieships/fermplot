"""Proof that a stored channel's reported unit and values still explain its stored values."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from uuid import UUID

import numpy as np

from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.models.domain import MeasurementType, MetricMapping, Unit, UnitResolutionState
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.services.channel_fetch import StoredChannel
from app.services.gas_flow_check import check_reported_channel_binding
from app.services.reported_values import reported_values
from app.services.unit_conversion import normalize_value
from app.services.unit_resolution import UnitResolver


def reported_values_explain_channel(
    chunks: Sequence[StoredChannel],
    mapping: MetricMapping | None,
    approval: PilotMetricApproval,
    *,
    units: Mapping[UUID, Unit],
    resolver: UnitResolver,
    metric: MeasurementType,
) -> bool:
    """Whether the reported unit and values explain every stored value of a channel's rows.

    Gas-flow bindings can use an explicit unit choice. Other bindings require
    the reported symbol to resolve to the stored source unit.
    Zero and non-finite values convert to themselves under every factor, so a channel
    stored in another unit than its source needs one finite, non-zero value as well.
    """
    if mapping is None:
        return False
    gas_flow = metric.quantity_kind in GAS_FLOW_KINDS
    binding = check_reported_channel_binding(mapping, metric, resolver, label=mapping.column_name)
    if binding is None or binding.unit_state is not UnitResolutionState.RESOLVED:
        return False

    target = units[approval.canonical_unit_id]
    relative_tolerance = 1e-9 if gas_flow else 0.0
    converted = witnessed = False
    for stored in chunks:
        channel = stored.channel
        source = units.get(channel.source_unit_id)
        values = reported_values(stored)
        if (
            channel.unit_id != target.id
            or channel.measurement_type_version != metric.current_version
            or channel.unit_resolution != "resolved"
            or source is None
            or source.id not in approval.source_unit_ids
            or binding.unit_id != source.id
            or values is None
        ):
            return False
        if source.id == target.id:
            continue
        converted = True
        expected = np.array(
            [
                normalize_value(value, source, target) if math.isfinite(value) else value
                for value in values.tolist()
            ],
            dtype=np.float64,
        )
        if not np.isclose(
            stored.stored_value, expected, rtol=relative_tolerance, atol=0.0, equal_nan=True
        ).all():
            return False
        witnessed = witnessed or bool((np.isfinite(values) & (values != 0)).any())
    return witnessed or not converted
