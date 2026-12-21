"""Channel rows rebuilt from stored rows, and point reasons read from both stores."""

from uuid import UUID

from sqlalchemy import String, and_, case, cast, literal, null, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementChannel, MeasurementNormalized
from app.schemas.common import DIGEST_PATTERN
from app.services.column_resolution import PROFILE_METHOD
from app.services.measurement_channels import write_generation_channels
from app.services.scientific_eligibility import (
    EVIDENCE_KEY,
    MAPPING_UNCONFIRMED,
    REVIEW_KEY,
    UnitFingerprints,
)
from app.services.stored_channel_eligibility import stored_channel_ineligibility


def rewrite_run_channels(db: Session, run_id: UUID) -> None:
    """Replace a run's channel rows with the ones its curated and normalized rows give now."""
    db.flush()
    db.expire_all()
    db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run_id).delete()
    curated = db.scalars(select(Measurement).where(Measurement.run_id == run_id)).all()
    by_job: dict[UUID, list[Measurement]] = {}
    for point in curated:
        by_job.setdefault(point.ingestion_job_id, []).append(point)
    for job_id, points in by_job.items():
        normalized = db.scalars(
            select(MeasurementNormalized).where(
                MeasurementNormalized.id.in_([point.normalized_measurement_id for point in points])
            )
        ).all()
        write_generation_channels(db, job_id, points, normalized)
    db.flush()


def point_reasons(db: Session, run_id: UUID, unit_fingerprints) -> tuple[dict, dict]:
    """Return a run's unit-ineligibility reasons as its channel rows and its row tables give them.

    Each side maps ``(segment id, row index)`` to the point's reason.
    """
    db.expire_all()
    stored = {}
    for channel in db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
    ):
        decided = stored_channel_ineligibility(channel, unit_fingerprints=unit_fingerprints)
        for row in channel.row_index:
            stored[(channel.acquisition_source_segment_id, row)] = decided.at(row)
    rows = {
        (point.acquisition_source_segment_id, point.observation_origin["row_index"]): reason
        for point, reason in db.execute(
            select(
                Measurement,
                measurement_ineligibility_reason(
                    Measurement,
                    MeasurementNormalized,
                    unit_fingerprints=unit_fingerprints,
                ),
            )
            .outerjoin(
                MeasurementNormalized,
                MeasurementNormalized.id == Measurement.normalized_measurement_id,
            )
            .where(Measurement.run_id == run_id)
        ).all()
    }
    return stored, rows


def measurement_ineligibility_reason(measurement, normalized, *, unit_fingerprints: dict[str, str]):
    """Return a SQL primary unit-ineligibility reason, or NULL for admitted evidence.

    Callers must outer-join the normalized row and count exclusions before reduction.
    Neither finite values nor quality choose which acquisition is eligible. A review
    can establish missing historical evidence; it cannot override a missing or
    unresolved unit, a substituted default, a different generation's metric/unit
    identity or an unconfirmed mapping. Exact matches and reviewed channel rules with a
    profile revision or specified-schema digest qualify. Evidence that does not record the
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
        unit_fingerprints.adopt_canonical
        if isinstance(unit_fingerprints, UnitFingerprints)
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
            and_(
                evidence["source_profile_revision_id"].astext.is_(None),
                evidence["specified_schema_digest"].astext.op("~")(DIGEST_PATTERN).is_not(True),
            ),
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
