"""Generation-pinned source-unit evidence shared by scientific reads and inventory."""

from collections.abc import Iterable, Mapping
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import String, and_, case, cast, func, literal, null, select
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Case
from sqlalchemy.sql.selectable import Exists

from app.core.feed_rates import FEED_RATES
from app.core.gas_references import GAS_CHECK_VERSION
from app.core.quantity_kinds import CELL_DENSITY_ROOT, GAS_FLOW_KINDS, PAIRED_TITER_SOURCE_UNITS
from app.core.record_producers import header_unit
from app.models.domain import (
    AssayResult,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Unit,
    UnitResolutionState,
)
from app.schemas.common import DIGEST_PATTERN
from app.schemas.gas_specs import GAS_INPUT_UNITS
from app.services.column_resolution import PROFILE_METHOD, ColumnResolution
from app.services.gas_flow_check import GasFlowStamp
from app.services.species_conversion import Formulas, SpeciesBasis
from app.services.unit_conversion import conversion_root, units_share_dimension
from app.services.unit_resolution import UnitResolver

EVIDENCE_KEY = "scientific_unit_evidence"
REVIEW_KEY = "scientific_unit_review"
MAPPING_UNCONFIRMED = "mapping_unconfirmed"
RESULT_CENSORED = "result_censored"
GAS_FLOW_CHECK_KEY = "gas_flow_check"
GAS_FLOW_UNCHECKED = "gas_flow_unchecked"

# Only the single-run plot and reported-value exports use this set. An explicit
# withholding, incompatible dimension or missing gas check still blocks display.
REPORTABLE_REASONS = frozenset(
    {
        MAPPING_UNCONFIRMED,
        "reported_unit_missing",
        "reported_unit_unresolved",
        "canonical_unit_missing",
        "unit_evidence_unreviewed",
        "evidence_unresolved",
    }
)


class UnitFingerprints(dict[str, str]):
    """Each metric's unit-evidence fingerprint, keyed by metric id.

    ``adopt_canonical`` maps each metric whose active-plan approval says
    ``absent_unit: adopt_canonical`` to the canonical unit that approval names.
    ``gas_flow_metric_ids`` maps each gas-flow metric to its current role.
    ``unit_trees`` pins the conversion tree for reviews in the reported unit.
    ``through_species`` holds, for each metric whose assays convert through its species,
    the fingerprint that evidence of such a conversion records, and ``formulas`` the
    species formulas it was read with.
    """

    def __init__(
        self,
        fingerprints: Mapping[str, str] | Iterable[tuple[str, str]] = (),
        adopt_canonical: dict[str, str] | None = None,
        gas_flow_metric_ids: dict[str, str] | None = None,
        through_species: dict[str, str] | None = None,
        formulas: Formulas | None = None,
        unit_trees: dict[str, str] | None = None,
        reported_kinds: dict[str, str] | None = None,
    ) -> None:
        super().__init__(fingerprints)
        self.adopt_canonical = dict(adopt_canonical or {})
        self.gas_flow_metric_ids = dict(gas_flow_metric_ids or {})
        self.through_species = dict(through_species or {})
        self.formulas = dict(formulas or {})
        self.unit_trees = unit_trees or {}
        self.reported_kinds = reported_kinds or {}

    def reported_unit_pin(self, metric_id: str, unit_id: str) -> str | None:
        """Bind a file review to its quantity kind without changing existing catalog pins."""
        kind = self.reported_kinds.get(metric_id)
        tree = self.unit_trees.get(unit_id)
        return f"{kind}:{tree}" if kind is not None and tree is not None else None


def gas_flow_stamp_matches(stamp: object, role: str | None) -> bool:
    """Require a current check of the channel's gas-flow role."""
    return (
        isinstance(stamp, dict)
        and type(stamp.get("version")) is int
        and stamp["version"] == GAS_CHECK_VERSION
        and stamp.get("role") == role
    )


def record_assay_unit_evidence(
    result: AssayResult,
    metric: MeasurementType,
    source_unit: Unit | None,
    canonical_unit: Unit | None,
    *,
    catalogue_fingerprint: str,
    basis: SpeciesBasis | None = None,
) -> None:
    """Pin assay unit meaning even when a text result has no canonical numeric value."""
    metadata = dict(result.result_metadata or {})
    if EVIDENCE_KEY in metadata or REVIEW_KEY in metadata:
        raise ValueError("Scientific unit evidence is server-owned")
    metadata[EVIDENCE_KEY] = assay_unit_evidence(
        result,
        metric,
        source_unit,
        canonical_unit,
        catalogue_fingerprint=catalogue_fingerprint,
        basis=basis,
    )
    result.result_metadata = metadata


def assay_unit_evidence(
    result: AssayResult,
    metric: MeasurementType,
    source_unit: Unit | None,
    canonical_unit: Unit | None,
    *,
    catalogue_fingerprint: str,
    basis: SpeciesBasis | None = None,
) -> dict[str, object]:
    """Return the unit evidence of one assay result in ``source_unit``.

    A value converted through a species also pins the species and the molar mass used.
    """
    evidence: dict[str, object] = {
        "schema_version": 1,
        "catalogue_fingerprint": catalogue_fingerprint,
        "assay_result_id": str(result.id),
        "metric_id": str(metric.id),
        "metric_version": result.measurement_type_version,
        "source_unit_id": str(source_unit.id) if source_unit is not None else None,
        "canonical_unit_id": str(canonical_unit.id) if canonical_unit is not None else None,
        "unit_resolution": (
            "absent"
            if source_unit is None
            else "canonical_missing"
            if canonical_unit is None
            else "resolved"
            if basis is not None or units_share_dimension(source_unit, canonical_unit)
            else "incompatible"
        ),
    }
    if basis is not None:
        evidence |= {"species": basis.species, "molar_mass": basis.molar_mass}
    return evidence


def assay_ineligibility_reason(
    result: type[AssayResult],
    *,
    unit_fingerprints: dict[str, str],
) -> Case[str | None]:
    """Return SQL unit exclusion independently of assay numeric availability or quality."""
    evidence = result.result_metadata[EVIDENCE_KEY]
    review = result.result_metadata[REVIEW_KEY]
    fingerprints = literal(unit_fingerprints, type_=JSONB)
    through_species = literal(
        unit_fingerprints.through_species
        if isinstance(unit_fingerprints, UnitFingerprints)
        else {},
        type_=JSONB,
    )
    metric_key = cast(result.measurement_type_id, String)
    recorded_fingerprint = case(
        (evidence["species"].astext.is_(None), fingerprints[metric_key].astext),
        else_=through_species[metric_key].astext,
    )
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
        evidence["catalogue_fingerprint"].astext == recorded_fingerprint,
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


def assay_import_gap() -> Exists:
    """Did import omit readings for this assay metric in its own file?"""
    return (
        select(IngestionJob.id)
        .join(MeasurementType, MeasurementType.id == AssayResult.measurement_type_id)
        .correlate(AssayResult)
        .where(
            IngestionJob.id == AssayResult.ingestion_job_id,
            IngestionJob.step_details["assay_ingest"]["omitted_metrics"].bool_op("?")(
                MeasurementType.code
            ),
        )
        .exists()
    )


def run_assay_ineligibility_reason(
    result: type[AssayResult],
    metric: type[MeasurementType],
    *,
    unit_fingerprints: dict[str, str],
) -> Case[str | None]:
    """Return the assay exclusion run reads report, naming a metric with no canonical unit.

    Unit evidence recorded while the metric had no canonical unit never resolves, so the
    missing canonical unit is the cause a scientist can act on. A censored result is
    ``result_censored`` only when nothing else withholds it, as censoring is a fact about
    its numeric value, which ranks after its identity and unit meaning.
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
        (unit_reason.is_not(None), unit_reason),
        (result.censoring.is_not(None), RESULT_CENSORED),
        else_=null(),
    )


def retained_profile_revisions(
    db: Session, source_id: UUID, mappings: Iterable[MetricMapping]
) -> dict[UUID, str]:
    """Return the binding revision of each retained profile mapping with prior evidence."""
    mapping_ids = [
        mapping.id for mapping in mappings if mapping.resolution_method == PROFILE_METHOD
    ]
    if not mapping_ids:
        return {}
    mapping_id = MeasurementChannel.metric_mapping_id
    revision_id = MeasurementChannel.unit_evidence["source_profile_revision_id"].astext
    return dict(
        db.execute(
            select(mapping_id, revision_id)
            .where(
                MeasurementChannel.data_source_id == source_id,
                mapping_id.in_(mapping_ids),
                revision_id.is_not(None),
            )
            .ext(distinct_on(mapping_id))
            .order_by(mapping_id, MeasurementChannel.id)
        ).all()
    )


class NormalizedEvidenceTarget(Protocol):
    """In-memory normalized point fields read and updated with unit evidence."""

    original_unit_id: UUID | None
    unit_id: UUID | None
    unit_resolution: str
    norm_metadata: dict[str, Any] | None


_REFERENCE_UNITS = {
    **GAS_INPUT_UNITS,
    **PAIRED_TITER_SOURCE_UNITS,
    **{kind: rate.unit for kind, rate in FEED_RATES.items()},
    "optical_density": "AU",
    "partial_pressure": "kPa",
    "density": "g/L",
    "cumulative_volume_delivered": "L",
    "cumulative_volume_withdrawn": "L",
    "cumulative_mass_delivered": "kg",
    "vessel_mass": "kg",
    "bottle_mass": "kg",
}


def reviewed_column_units(
    mappings: Mapping[str, MetricMapping],
    metrics: Mapping[UUID, MeasurementType],
    units: UnitResolver,
    fingerprints: UnitFingerprints,
) -> dict[str, str | None]:
    """Check file-unit evidence once per confirmed or rule-bound column."""
    return {
        name: _reviewed_file_unit(
            metric, name, mapping.unit_symbol_raw, mapping.unit_id, units, fingerprints
        )
        for name, mapping in mappings.items()
        if (mapping.is_confirmed or mapping.unit_origin == "profile")
        and mapping.measurement_type_id is not None
        and (metric := metrics.get(mapping.measurement_type_id)) is not None
    }


def _reviewed_file_unit(
    metric: MeasurementType,
    column_name: str,
    symbol: str | None,
    chosen: UUID | None,
    units: UnitResolver,
    fingerprints: UnitFingerprints,
) -> str | None:
    """Pin a reviewed source unit only for this column, without assigning a global default."""
    if metric.default_unit_id is not None or chosen is None:
        return None
    # A rule can supply the chosen unit while a long-table tag is the only file evidence.
    stated = units.resolve_stated(symbol if symbol is not None else header_unit(column_name)).unit
    if stated is None or stated.id != chosen:
        return None
    root = conversion_root(stated)
    kind = metric.quantity_kind
    if kind == "concentration":
        compatible = root.symbol in {"g/L", "mM", CELL_DENSITY_ROOT}
    elif kind == "active_titer":
        compatible = root.unit_type in {
            "activity_concentration",
            "catalytic_activity_concentration",
        }
    elif kind in ("inlet_gas_fraction", "outlet_gas_fraction"):
        compatible = root.symbol in {"%", "1", "mol/mol"}
    elif kind in ("amount_in_vessel", "cumulative_amount_delivered", "cumulative_amount_removed"):
        compatible = root.symbol in {"g", "kg", "mol"}
    else:
        reference = units.resolve(_REFERENCE_UNITS.get(kind or "")).unit
        compatible = reference is not None and units_share_dimension(reference, stated)
    return fingerprints.reported_unit_pin(str(metric.id), str(chosen)) if compatible else None


def record_normalization_unit_evidence(
    normalized: NormalizedEvidenceTarget,
    mapping: MetricMapping,
    metric: MeasurementType,
    *,
    catalogue_fingerprint: str,
    reviewed_unit_pin: str | None = None,
    rules_revision_id: UUID | str | None = None,
    specified_schema_digest: str | None = None,
    gas_flow_stamp: GasFlowStamp | None = None,
) -> None:
    """Capture the actual mapping decision when a normalized point is authored.

    This records source-unit meaning independently of numeric availability and quality.
    Catalogue approval and acquisition selection are separate scientific requirements.
    Rule-based mappings identify the approved revision or the file-specific reviewed schema.
    """
    metadata = dict(normalized.norm_metadata or {})
    unit_origin = mapping.unit_origin
    if metadata.get("unit_assumption") == "metric_default":
        unit_origin = "metric_default"
    elif unit_origin == "metric_default":
        unit_origin = None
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
        "unit_origin": unit_origin,
    }
    if reviewed_unit_pin is not None:
        evidence["reviewed_unit_pin"] = reviewed_unit_pin
    if mapping.resolution_method == PROFILE_METHOD and specified_schema_digest is not None:
        evidence["specified_schema_digest"] = specified_schema_digest
    elif mapping.resolution_method == PROFILE_METHOD:
        evidence["source_profile_revision_id"] = (
            None if rules_revision_id is None else str(rules_revision_id)
        )
    if gas_flow_stamp is not None:
        evidence[GAS_FLOW_CHECK_KEY] = gas_flow_stamp
    metadata[EVIDENCE_KEY] = evidence
    normalized.norm_metadata = metadata


def channel_ineligibility_reason(
    column_name: str,
    resolution: ColumnResolution | None,
    units: UnitResolver,
    *,
    unit_fingerprints: UnitFingerprints,
    file_symbol: str | None,
) -> str | None:
    """Give a bound channel's fresh points a unit reason; test_staged_source_withheld pins it."""
    if resolution is None or resolution.ignore_reason is not None or resolution.binding_refused:
        return None
    if resolution.metric is None:
        return MAPPING_UNCONFIRMED
    metric = resolution.metric
    if metric.quantity_kind in GAS_FLOW_KINDS and not gas_flow_stamp_matches(
        resolution.gas_flow_stamp, metric.quantity_kind
    ):
        return GAS_FLOW_UNCHECKED
    if resolution.method not in ("exact", PROFILE_METHOD):
        return MAPPING_UNCONFIRMED
    canonical = units.by_id(metric.default_unit_id)
    if resolution.unit_state in (UnitResolutionState.ABSENT, UnitResolutionState.ABSENT_DEFAULT):
        adopting = unit_fingerprints.adopt_canonical
        adopted = canonical is not None and adopting.get(str(metric.id)) == str(canonical.id)
        return None if adopted else "reported_unit_missing"
    source = units.by_id(resolution.unit_id)
    if resolution.unit_state is UnitResolutionState.EXPLICIT_UNRESOLVED or source is None:
        return "reported_unit_unresolved"
    if canonical is None:
        if (
            resolution.method == PROFILE_METHOD
            and resolution.unit_origin == "profile"
            and _reviewed_file_unit(
                metric, column_name, file_symbol, source.id, units, unit_fingerprints
            )
            is not None
        ):
            return None
        return "unit_evidence_unreviewed"
    if source.id != canonical.id and not units_share_dimension(source, canonical):
        return "reported_unit_incompatible"
    return None
