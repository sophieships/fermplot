"""Generation-pinned source-unit evidence shared by scientific reads and inventory."""

from uuid import UUID

from sqlalchemy import String, and_, case, cast, func, literal, null, or_
from sqlalchemy.dialects.postgresql import JSONB

from app.models.domain import (
    AssayResult,
    MeasurementNormalized,
    MeasurementType,
    MetricMapping,
    Unit,
    UnitResolutionState,
)
from app.schemas.common import DIGEST_PATTERN
from app.services.column_resolution import PROFILE_METHOD, ColumnResolution
from app.services.unit_conversion import units_share_dimension
from app.services.unit_resolution import UnitResolver

EVIDENCE_KEY = "scientific_unit_evidence"
REVIEW_KEY = "scientific_unit_review"
MAPPING_UNCONFIRMED = "mapping_unconfirmed"


class UnitFingerprints(dict[str, str]):
    """Each metric's unit-evidence fingerprint, keyed by metric id.

    ``adopt_canonical`` maps each metric whose active-plan approval says
    ``absent_unit: adopt_canonical`` to the canonical unit that approval names.
    """

    def __init__(self, fingerprints=(), adopt_canonical: dict[str, str] | None = None):
        super().__init__(fingerprints)
        self.adopt_canonical = dict(adopt_canonical or {})


def record_assay_unit_evidence(
    result: AssayResult,
    metric: MeasurementType,
    source_unit: Unit | None,
    canonical_unit: Unit | None,
    *,
    catalogue_fingerprint: str,
) -> None:
    """Pin assay unit meaning even when a text result has no canonical numeric value."""
    metadata = dict(result.result_metadata or {})
    if EVIDENCE_KEY in metadata or REVIEW_KEY in metadata:
        raise ValueError("Scientific unit evidence is server-owned")
    metadata[EVIDENCE_KEY] = {
        "schema_version": 1,
        "catalogue_fingerprint": catalogue_fingerprint,
        "assay_result_id": str(result.id),
        "metric_id": str(metric.id),
        "metric_version": result.measurement_type_version,
        "source_unit_id": str(result.unit_id) if result.unit_id is not None else None,
        "canonical_unit_id": str(canonical_unit.id) if canonical_unit is not None else None,
        "unit_resolution": (
            "absent" if source_unit is None else "canonical_missing" if canonical_unit is None
            else "resolved" if units_share_dimension(source_unit, canonical_unit)
            else "incompatible"
        ),
    }
    result.result_metadata = metadata


def assay_ineligibility_reason(result, *, unit_fingerprints: dict[str, str]):
    """Return SQL unit exclusion independently of assay numeric availability or quality."""
    evidence = result.result_metadata[EVIDENCE_KEY]
    review = result.result_metadata[REVIEW_KEY]
    fingerprints = literal(unit_fingerprints, type_=JSONB)
    one = cast(literal("1"), JSONB)
    target_matches = and_(
        review["schema_version"] == one,
        review["assay_result_id"].astext == cast(result.id, String),
        review["metric_id"].astext == cast(result.measurement_type_id, String),
        review["metric_version"].astext.is_not_distinct_from(
            cast(result.measurement_type_version, String)
        ),
        review["source_unit_id"].astext.is_not_distinct_from(cast(result.unit_id, String)),
        review["canonical_unit_id"].astext.is_not_distinct_from(
            cast(result.canonical_unit_id, String)
        ),
    )
    recorded = and_(
        evidence["schema_version"] == one,
        evidence["catalogue_fingerprint"].astext
        == fingerprints[cast(result.measurement_type_id, String)].astext,
        evidence["assay_result_id"].astext == cast(result.id, String),
        evidence["metric_id"].astext == cast(result.measurement_type_id, String),
        evidence["metric_version"].astext == cast(result.measurement_type_version, String),
        evidence["source_unit_id"].astext == cast(result.unit_id, String),
        evidence["unit_resolution"].astext == "resolved",
        evidence["canonical_unit_id"].astext.is_not(None),
        result.canonical_unit_id.is_(None)
        | (evidence["canonical_unit_id"].astext == cast(result.canonical_unit_id, String)),
    )
    reviewed = and_(
        target_matches,
        review["decision"].astext == "safe",
        review["catalogue_fingerprint"].astext
        == fingerprints[cast(result.measurement_type_id, String)].astext,
        review["manifest_digest"].astext.op("~")(DIGEST_PATTERN),
        review["declared_canonical_unit_id"].astext.is_not(None),
    )
    return case(
        (and_(target_matches, review["decision"].astext == "withheld"), "observation_withheld"),
        (and_(target_matches, review["decision"].astext == "unresolved"), "evidence_unresolved"),
        (result.unit_id.is_(None), "reported_unit_missing"),
        (recorded | reviewed, null()),
        else_="unit_evidence_unreviewed",
    )


def run_assay_ineligibility_reason(result, metric, *, unit_fingerprints):
    """Return the assay exclusion run reads report, naming a metric with no canonical unit.

    Unit evidence recorded while the metric had no canonical unit never resolves, so the
    missing canonical unit is the cause a scientist can act on.
    """
    unit_reason = assay_ineligibility_reason(result, unit_fingerprints=unit_fingerprints)
    return case(
        (result.acquisition_id.is_(None), "acquisition_unresolved"),
        (
            and_(
                unit_reason == "unit_evidence_unreviewed",
                func.coalesce(result.canonical_unit_id, metric.default_unit_id).is_(None),
            ),
            "canonical_unit_missing",
        ),
        else_=unit_reason,
    )


def _unit_origin(
    normalized: MeasurementNormalized, mapping: MetricMapping, resolver: UnitResolver
) -> str | None:
    if normalized.original_unit_id is not None and mapping.resolution_method == PROFILE_METHOD:
        return "profile"
    if normalized.original_unit_id is not None:
        header = resolver.resolve(mapping.unit_symbol_raw).unit
        if header is not None and header.id == normalized.original_unit_id:
            return "header"
        return "mapping"
    if (normalized.norm_metadata or {}).get("unit_assumption") == "metric_default":
        return "metric_default"
    return None


def record_normalization_unit_evidence(
    normalized: MeasurementNormalized,
    mapping: MetricMapping,
    metric: MeasurementType,
    *,
    catalogue_fingerprint: str,
    resolver: UnitResolver,
    rules_revision_id: UUID | None = None,
) -> None:
    """Capture the actual mapping decision when a new normalization row is authored.

    This records source-unit meaning independently of numeric availability and quality.
    Catalogue approval and acquisition selection are separate scientific requirements.
    A mapping a channel rule made names the source profile revision the rule came from.
    """
    evidence = {
        "schema_version": 1,
        "catalogue_fingerprint": catalogue_fingerprint,
        "mapping_id": str(mapping.id),
        "mapping_confirmed": mapping.is_confirmed,
        "mapping_resolution_method": mapping.resolution_method,
        "metric_id": str(metric.id),
        "metric_version": metric.current_version,
        "source_unit_id": str(normalized.original_unit_id)
        if normalized.original_unit_id is not None
        else None,
        "effective_unit_id": str(normalized.unit_id) if normalized.unit_id is not None else None,
        "canonical_unit_id": str(metric.default_unit_id)
        if metric.default_unit_id is not None
        else None,
        "unit_resolution": normalized.unit_resolution,
        "unit_origin": _unit_origin(normalized, mapping, resolver),
    }
    if mapping.resolution_method == PROFILE_METHOD:
        evidence["source_profile_revision_id"] = (
            None if rules_revision_id is None else str(rules_revision_id)
        )
    normalized.norm_metadata = {**(normalized.norm_metadata or {}), EVIDENCE_KEY: evidence}


def measurement_ineligibility_reason(measurement, normalized, *, unit_fingerprints: dict[str, str]):
    """Return a SQL primary unit-ineligibility reason, or NULL for admitted evidence.

    Callers must outer-join the normalized row and count exclusions before reduction.
    Neither finite values nor quality choose which acquisition is eligible. A review
    can establish missing historical evidence; it cannot override a missing or
    unresolved unit, a substituted default, a different generation's metric/unit
    identity or a mapping that was neither an exact match, a reviewed channel rule naming
    its source profile revision, nor confirmed. Evidence that does not record the
    mapping's resolution method proves no exact match. A metric
    default adopted for a source that gave no unit is admitted only when the active
    plan's approval adopts that canonical unit and the creation evidence records the
    default as the unit's origin; a plain fingerprint mapping that is not
    ``UnitFingerprints`` adopts nothing.
    """
    evidence = normalized.norm_metadata[EVIDENCE_KEY]
    review = measurement.measurement_metadata[REVIEW_KEY]
    fingerprints = literal(unit_fingerprints, type_=JSONB)
    adopting = literal(
        unit_fingerprints.adopt_canonical if isinstance(unit_fingerprints, UnitFingerprints)
        else {},
        type_=JSONB,
    )
    one = cast(literal("1"), JSONB)
    method = evidence["mapping_resolution_method"].astext
    mapping_unconfirmed = and_(
        evidence.is_not(None),
        method.is_distinct_from("exact"),
        or_(
            method.is_distinct_from(PROFILE_METHOD),
            evidence["source_profile_revision_id"].astext.is_(None),
        ),
        evidence["mapping_confirmed"].is_distinct_from(cast(literal("true"), JSONB)),
    )
    same_review_target = and_(
        review["schema_version"] == one,
        review["normalized_id"].astext == cast(normalized.id, String),
        review["metric_id"].astext == cast(measurement.measurement_type_id, String),
        review["unit_id"].astext.is_not_distinct_from(cast(measurement.unit_id, String)),
        review["metric_version"].astext.is_not_distinct_from(
            cast(measurement.measurement_type_version, String)
        ),
    )
    recorded = and_(
        evidence["schema_version"] == one,
        evidence["catalogue_fingerprint"].astext
        == fingerprints[cast(normalized.measurement_type_id, String)].astext,
        evidence["metric_id"].astext == cast(normalized.measurement_type_id, String),
        evidence["metric_version"].astext == cast(normalized.measurement_type_version, String),
        evidence["source_unit_id"].astext == cast(normalized.original_unit_id, String),
        evidence["effective_unit_id"].astext == cast(normalized.unit_id, String),
        evidence["canonical_unit_id"].astext == cast(normalized.unit_id, String),
        evidence["unit_resolution"].astext == "resolved",
    )
    adopted_default = and_(
        adopting[cast(normalized.measurement_type_id, String)].astext
        == cast(normalized.unit_id, String),
        normalized.unit_resolution.in_(("absent", "absent_default")),
        normalized.original_unit_id.is_(None),
        normalized.norm_metadata["unit_assumption"].astext == "metric_default",
        evidence["schema_version"] == one,
        evidence["catalogue_fingerprint"].astext
        == fingerprints[cast(normalized.measurement_type_id, String)].astext,
        evidence["metric_id"].astext == cast(normalized.measurement_type_id, String),
        evidence["metric_version"].astext == cast(normalized.measurement_type_version, String),
        evidence["source_unit_id"].astext.is_(None),
        evidence["effective_unit_id"].astext == cast(normalized.unit_id, String),
        evidence["canonical_unit_id"].astext == cast(normalized.unit_id, String),
        evidence["unit_resolution"].astext == normalized.unit_resolution,
        evidence["unit_origin"].astext == "metric_default",
    )
    reviewed = and_(
        same_review_target,
        review["decision"].astext == "safe",
        review["catalogue_fingerprint"].astext
        == fingerprints[cast(measurement.measurement_type_id, String)].astext,
        review["manifest_digest"].astext.op("~")(DIGEST_PATTERN),
    )
    return case(
        (and_(same_review_target, review["decision"].astext == "withheld"), "observation_withheld"),
        (
            and_(same_review_target, review["decision"].astext == "unresolved"),
            "evidence_unresolved",
        ),
        (normalized.id.is_(None), "unit_provenance_missing"),
        (
            measurement.measurement_type_id.is_distinct_from(normalized.measurement_type_id),
            "metric_lineage_mismatch",
        ),
        (
            measurement.measurement_type_version.is_distinct_from(
                normalized.measurement_type_version
            ),
            "metric_lineage_mismatch",
        ),
        (measurement.unit_id.is_distinct_from(normalized.unit_id), "unit_lineage_mismatch"),
        (mapping_unconfirmed, MAPPING_UNCONFIRMED),
        (adopted_default, null()),
        (normalized.unit_resolution == "explicit_unresolved", "reported_unit_unresolved"),
        (normalized.unit_resolution == "incompatible", "reported_unit_incompatible"),
        (normalized.unit_resolution.in_(("absent", "absent_default")), "reported_unit_missing"),
        (normalized.original_unit_id.is_(None), "reported_unit_missing"),
        (normalized.unit_id.is_(None), "canonical_unit_missing"),
        (
            normalized.norm_metadata["unit_assumption"].astext.is_not(None),
            "source_unit_assumed",
        ),
        (recorded | reviewed, null()),
        else_="unit_evidence_unreviewed",
    )


def channel_ineligibility_reason(
    metric: MeasurementType,
    resolution: ColumnResolution,
    units: UnitResolver,
    *,
    unit_fingerprints: dict[str, str],
) -> str | None:
    """Give one bound channel's fresh rows the reason above; test_staged_source_withheld pins it."""
    if resolution.method not in ("exact", PROFILE_METHOD):
        return MAPPING_UNCONFIRMED
    canonical = units.by_id(metric.default_unit_id)
    if resolution.unit_state in (UnitResolutionState.ABSENT, UnitResolutionState.ABSENT_DEFAULT):
        adopting = (
            unit_fingerprints.adopt_canonical
            if isinstance(unit_fingerprints, UnitFingerprints)
            else {}
        )
        adopted = canonical is not None and adopting.get(str(metric.id)) == str(canonical.id)
        return None if adopted else "reported_unit_missing"
    source = units.by_id(resolution.unit_id)
    if resolution.unit_state is UnitResolutionState.EXPLICIT_UNRESOLVED or source is None:
        return "reported_unit_unresolved"
    if canonical is None:
        return "unit_evidence_unreviewed"
    if source.id != canonical.id and not units_share_dimension(source, canonical):
        return "reported_unit_incompatible"
    return None
