"""Proof that a stored channel's reported unit and values still explain its stored values."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from uuid import UUID

import numpy as np

from app.models.domain import MetricMapping, Unit
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.services.channel_cells import reported_values
from app.services.channel_fetch import StoredChannel
from app.services.unit_conversion import normalize_value
from app.services.unit_resolution import UnitResolver


def reported_values_explain_channel(
    chunks: Sequence[StoredChannel],
    mapping: MetricMapping | None,
    approval: PilotMetricApproval,
    *,
    units: Mapping[UUID, Unit],
    resolver: UnitResolver,
    metric_version: int,
) -> bool:
    """Whether the reported unit and values explain every stored value of a channel's rows.

    The unit symbol the source wrote is the one the channel's column mapping keeps.
    Zero and non-finite values convert to themselves under every factor, so a channel
    stored in another unit than its source needs one finite, non-zero value as well.
    """
    target = units[approval.canonical_unit_id]
    converted = witnessed = False
    for stored in chunks:
        channel = stored.channel
        source = units.get(channel.source_unit_id)
        values = reported_values(stored)
        if (
            channel.unit_id != target.id
            or channel.measurement_type_version != metric_version
            or channel.unit_resolution != "resolved"
            or source is None
            or source.id not in approval.source_unit_ids
            or mapping is None
            or resolver.resolve_stated(mapping.unit_symbol_raw).unit is not source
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
        if not (
            (stored.stored_value == expected)
            | (np.isnan(stored.stored_value) & np.isnan(expected))
        ).all():
            return False
        witnessed = witnessed or bool((np.isfinite(values) & (values != 0)).any())
    return witnessed or not converted
