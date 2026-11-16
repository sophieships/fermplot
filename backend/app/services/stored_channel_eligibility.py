"""Unit eligibility of the points a stored measurement channel holds."""

import re
from dataclasses import dataclass

from app.models.domain import MeasurementChannel
from app.schemas.common import DIGEST_PATTERN
from app.services.column_resolution import PROFILE_METHOD
from app.services.scientific_eligibility import MAPPING_UNCONFIRMED, UnitFingerprints


@dataclass(frozen=True)
class ChannelIneligibility:
    """The unit-ineligibility reasons of one stored channel's points.

    Attributes:
        reason: Reason of every point ``reviewed`` does not name; None when admitted.
        reviewed: Reason by row index, for each point whose review gives it another reason.
    """

    reason: str | None
    reviewed: dict[int, str | None]

    def at(self, row_index: int) -> str | None:
        """Return the reason of the point at ``row_index``."""
        return self.reviewed.get(row_index, self.reason)


def _astext(document, key: str) -> str | None:
    value = document.get(key) if isinstance(document, dict) else None
    return value if value is None or isinstance(value, str) else str(value)


def _is_one(document, key: str) -> bool:
    value = document.get(key) if isinstance(document, dict) else None
    return type(value) in (int, float) and value == 1


def _stored_channel_reason(
    channel: MeasurementChannel, fingerprint: str | None, adopted_unit: str | None
) -> tuple[str | None, bool]:
    evidence = channel.unit_evidence
    metric_id = str(channel.measurement_type_id)
    unit_id = None if channel.unit_id is None else str(channel.unit_id)
    version = channel.measurement_type_version
    method = _astext(evidence, "mapping_resolution_method")
    if (
        evidence is not None
        and method != "exact"
        and (
            method != PROFILE_METHOD
            or _astext(evidence, "source_profile_revision_id") is None
        )
        and evidence.get("mapping_confirmed") is not True
    ):
        return MAPPING_UNCONFIRMED, False
    pinned = (
        _is_one(evidence, "schema_version")
        and fingerprint is not None
        and _astext(evidence, "catalogue_fingerprint") == fingerprint
        and _astext(evidence, "metric_id") == metric_id
        and version is not None
        and _astext(evidence, "metric_version") == str(version)
        and unit_id is not None
        and _astext(evidence, "effective_unit_id") == unit_id
        and _astext(evidence, "canonical_unit_id") == unit_id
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
    """Return the reasons ``measurement_ineligibility_reason`` gives a stored channel's points.

    The channel row holds once what the row form reads from every point: the metric and
    its version, the canonical and source units, ``unit_resolution`` and ``unit_evidence``.
    They decide ``reason``. Only the review varies by point: ``unit_review`` maps a row
    index to the review document its curated row holds, and a point's entry stands in for
    the document's ``normalized_id`` target. A review appears in ``reviewed`` only where
    it changes the point's reason.

    A channel row is written from curated rows that agree with their normalized rows and
    records a metric-default assumption only as its evidence's ``unit_origin``, so it holds
    no state for ``unit_provenance_missing``, ``metric_lineage_mismatch``,
    ``unit_lineage_mismatch`` or ``source_unit_assumed``.
    """
    metric_id = str(channel.measurement_type_id)
    unit_id = None if channel.unit_id is None else str(channel.unit_id)
    version = channel.measurement_type_version
    fingerprint = unit_fingerprints.get(metric_id)
    adopting = (
        unit_fingerprints.adopt_canonical
        if isinstance(unit_fingerprints, UnitFingerprints)
        else {}
    )
    constant, reviewable = _stored_channel_reason(channel, fingerprint, adopting.get(metric_id))
    reviewed: dict[int, str | None] = {}
    for row_index, review in (channel.unit_review or {}).items():
        if not (
            _is_one(review, "schema_version")
            and _astext(review, "normalized_id") is not None
            and _astext(review, "metric_id") == metric_id
            and _astext(review, "unit_id") == unit_id
            and _astext(review, "metric_version") == (None if version is None else str(version))
        ):
            continue
        decision = _astext(review, "decision")
        if decision == "withheld":
            reason = "observation_withheld"
        elif decision == "unresolved":
            reason = "evidence_unresolved"
        elif (
            reviewable
            and decision == "safe"
            and fingerprint is not None
            and _astext(review, "catalogue_fingerprint") == fingerprint
            and re.search(DIGEST_PATTERN, _astext(review, "manifest_digest") or "")
        ):
            reason = None
        else:
            continue
        if reason != constant:
            reviewed[int(row_index)] = reason
    return ChannelIneligibility(constant, reviewed)
