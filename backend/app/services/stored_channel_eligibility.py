"""Unit eligibility of the points a stored measurement channel holds."""

import math
import re
from bisect import bisect_right
from dataclasses import dataclass

from app.models.domain import MeasurementChannel
from app.schemas.common import DIGEST_PATTERN
from app.services.column_resolution import PROFILE_METHOD
from app.services.scientific_eligibility import (
    GAS_FLOW_CHECK_KEY,
    GAS_FLOW_UNCHECKED,
    MAPPING_UNCONFIRMED,
    UnitFingerprints,
    gas_flow_stamp_matches,
)


@dataclass(frozen=True)
class ChannelIneligibility:
    """The unit-ineligibility reasons of one stored channel's points.

    Attributes:
        reason: Reason of every point ``reviewed`` does not cover; None when admitted.
        reviewed: Sorted, disjoint ``(first row index, last row index, reason)`` ranges of
            the points whose review gives them another reason.
    """

    reason: str | None
    reviewed: tuple[tuple[int, int, str | None], ...]

    def at(self, row_index: int) -> str | None:
        """Return the reason of the point at ``row_index``."""
        position = bisect_right(self.reviewed, (row_index, math.inf)) - 1
        if position >= 0 and self.reviewed[position][1] >= row_index:
            return self.reviewed[position][2]
        return self.reason


def _astext(document: object, key: str) -> str | None:
    value = document.get(key) if isinstance(document, dict) else None
    return value if value is None or isinstance(value, str) else str(value)


def _is_number(document: object, key: str, number: int) -> bool:
    value = document.get(key) if isinstance(document, dict) else None
    return type(value) in (int, float) and value == number


def _stored_channel_reason(
    channel: MeasurementChannel,
    fingerprint: str | None,
    adopted_unit: str | None,
    gas_role: str | None,
    reported_pin: str | None,
) -> tuple[str | None, bool]:
    evidence = channel.unit_evidence
    if gas_role is not None and not gas_flow_stamp_matches(
        evidence.get(GAS_FLOW_CHECK_KEY) if isinstance(evidence, dict) else None, gas_role
    ):
        return GAS_FLOW_UNCHECKED, False
    metric_id = str(channel.measurement_type_id)
    unit_id = None if channel.unit_id is None else str(channel.unit_id)
    version = channel.measurement_type_version
    method = _astext(evidence, "mapping_resolution_method")
    reviewed = method == PROFILE_METHOD and (
        _astext(evidence, "source_profile_revision_id") is not None
        or re.fullmatch(DIGEST_PATTERN, _astext(evidence, "specified_schema_digest") or "")
        is not None
    )
    if (
        evidence is not None
        and method != "exact"
        and not reviewed
        and evidence.get("mapping_confirmed") is not True
    ):
        return MAPPING_UNCONFIRMED, False
    pinned = (
        evidence is not None
        and _is_number(evidence, "schema_version", 1)
        and fingerprint is not None
        and _astext(evidence, "catalogue_fingerprint") == fingerprint
        and _astext(evidence, "metric_id") == metric_id
        and version is not None
        and _astext(evidence, "metric_version") == str(version)
        and unit_id is not None
        and _astext(evidence, "effective_unit_id") == unit_id
        and (
            _astext(evidence, "canonical_unit_id") == unit_id
            or (
                _astext(evidence, "canonical_unit_id") is None
                and (reviewed or evidence.get("mapping_confirmed") is True)
                and channel.source_unit_id == channel.unit_id
                and reported_pin is not None
                and _astext(evidence, "reviewed_unit_pin") == reported_pin
            )
        )
    )
    absent = channel.unit_resolution in ("absent", "absent_default")
    if (
        pinned
        and absent
        and adopted_unit == unit_id
        and channel.source_unit_id is None
        and _astext(evidence, "source_unit_id") is None
        and _astext(evidence, "unit_resolution") == channel.unit_resolution
        and _astext(evidence, "unit_origin") == "metric_default"
    ):
        return None, False
    if channel.unit_resolution == "explicit_unresolved":
        return "reported_unit_unresolved", False
    if channel.unit_resolution == "incompatible":
        return "reported_unit_incompatible", False
    if absent or channel.source_unit_id is None:
        return "reported_unit_missing", False
    if unit_id is None:
        return "canonical_unit_missing", False
    if (
        pinned
        and _astext(evidence, "source_unit_id") == str(channel.source_unit_id)
        and _astext(evidence, "unit_resolution") == "resolved"
    ):
        return None, False
    return "unit_evidence_unreviewed", True


def stored_channel_ineligibility(
    channel: MeasurementChannel, *, unit_fingerprints: dict[str, str]
) -> ChannelIneligibility:
    """Return the scientific eligibility reasons for a stored channel's points.

    The channel row holds once the metric and its version, the canonical and source units,
    ``unit_resolution``, and ``unit_evidence``. They decide the base ``reason``. Only the
    review varies by point: ``unit_review`` groups the row-index ranges that share one
    review, and a range appears in ``reviewed`` only where the review changes the reason.
    A channel row holds no state for ``unit_provenance_missing``,
    ``metric_lineage_mismatch``, ``unit_lineage_mismatch``, or ``source_unit_assumed``.
    """
    if channel.measurement_type_id is None:
        return ChannelIneligibility(MAPPING_UNCONFIRMED, ())
    metric_id = str(channel.measurement_type_id)
    unit_id = None if channel.unit_id is None else str(channel.unit_id)
    version = channel.measurement_type_version
    fingerprint = unit_fingerprints.get(metric_id)
    adopting = (
        unit_fingerprints.adopt_canonical if isinstance(unit_fingerprints, UnitFingerprints) else {}
    )
    gas_role = (
        unit_fingerprints.gas_flow_metric_ids.get(metric_id)
        if isinstance(unit_fingerprints, UnitFingerprints)
        else None
    )
    reported_pin = (
        unit_fingerprints.reported_unit_pin(metric_id, unit_id)
        if isinstance(unit_fingerprints, UnitFingerprints) and unit_id is not None
        else None
    )
    constant, reviewable = _stored_channel_reason(
        channel, fingerprint, adopting.get(metric_id), gas_role, reported_pin
    )
    if constant == GAS_FLOW_UNCHECKED:
        return ChannelIneligibility(constant, ())
    version_text = None if version is None else str(version)
    review = channel.unit_review
    groups = (review or {}).get("groups") or [] if _is_number(review, "schema_version", 2) else []
    ranges: list[tuple[int, int, str | None]] = []
    for group in groups:
        if not (
            _astext(group, "metric_id") == metric_id
            and _astext(group, "unit_id") == unit_id
            and _astext(group, "metric_version") == version_text
        ):
            continue
        decision = _astext(group, "decision")
        if decision == "withheld":
            reason = "observation_withheld"
        elif decision == "unresolved":
            reason = "evidence_unresolved"
        elif (
            reviewable
            and decision == "safe"
            and fingerprint is not None
            and _astext(group, "catalogue_fingerprint") == fingerprint
            and any(
                isinstance(digest, str) and re.search(DIGEST_PATTERN, digest)
                for digest in group.get("manifest_digests") or []
            )
        ):
            reason = None
        else:
            continue
        if reason != constant:
            ranges.extend((first, last, reason) for first, last in group["rows"])
    return ChannelIneligibility(constant, tuple(sorted(ranges, key=lambda item: item[:2])))
