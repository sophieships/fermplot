"""Bounded coherent extraction and physical coordinate resolution for scalar inputs."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import String, and_, case, cast, func, literal, null, select
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.orm import Session, attributes

from app.core.authorization import workspace_not_found
from app.models.domain import (
    Acquisition,
    AssayResult,
    Measurement,
    MeasurementNormalized,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Unit,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.retained_inputs import (
    RetainedNumber,
    RetainedObservation,
    RetainedUnit,
    RetainedWindow,
)
from app.schemas.scientific_specs import ScientificSpecV1, evaluator_input_basis
from app.schemas.series import AcquisitionRead, ObservationOrigin
from app.services.scientific_rate_units import (
    load_rate_units, matching_rate_approval, rate_approval_error,
)
from app.services.catalogue_readiness import (
    CatalogueTooLarge,
    _chain_identity,
    load_bounded_catalogue,
    validate_pilot_catalogue,
)
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_catalog import scientific_catalog_fingerprint
from app.services.scientific_eligibility import (
    assay_ineligibility_reason,
    measurement_ineligibility_reason,
)
from app.services.scientific_methods import ReasonCode
from app.services.unit_conversion import normalize_value

MAX_RECORD_BYTES = 4 * 1024**2
MAX_CONTEXT_BYTES = 5 * 1024**2
ORIGIN_ADAPTER = TypeAdapter(ObservationOrigin)


def bounded_json(expression):
    """Reject oversized projected evidence before the driver can allocate its payload."""
    size = func.octet_length(cast(expression, String))
    return case((size <= MAX_RECORD_BYTES, expression), else_=null()), size


def catalogue(db: Session, plan: PilotCataloguePlan, metric_id: UUID):
    """Validate the complete approved catalogue after bounding its database representation."""
    try:
        metrics, units, aliases = load_bounded_catalogue(db, limit_bytes=MAX_CONTEXT_BYTES)
        rate_units = load_rate_units(db)
    except CatalogueTooLarge as exc:
        raise RetainedStorageError("retained_catalogue_limit") from exc
    report = validate_pilot_catalogue(plan, metrics, units, aliases,
                                      rate_units=rate_units)
    if not report["ready"]:
        raise RetainedStorageError("retained_catalogue_unapproved")
    approved = next((item for item in plan.metrics if item.metric_id == metric_id), None)
    if approved is None:
        raise RetainedStorageError("retained_metric_unapproved")
    by_unit = {item.id: item for item in units}
    for unit in units:
        # All chains were checked by catalogue approval; prevent lazy catalogue reads.
        attributes.set_committed_value(unit, "base_unit", by_unit.get(unit.base_unit_id))
    metric = next(item for item in metrics if item.id == metric_id)
    return metric, approved, by_unit, report, scientific_catalog_fingerprint(db)


def retained_units(units: dict[UUID, Unit]) -> tuple[RetainedUnit, ...]:
    """Freeze exact transforms used by approval and canonical-to-output conversion."""
    return tuple(
        RetainedUnit(
            id=unit.id,
            symbol=unit.symbol,
            base_unit_id=unit.base_unit_id,
            factor_numerator=unit.conversion_factor_numerator,
            factor_denominator=unit.conversion_factor_denominator,
            offset_numerator=unit.conversion_offset_numerator,
            offset_denominator=unit.conversion_offset_denominator,
        )
        for unit in sorted(units.values(), key=lambda item: item.id.int)
    )


def observation_query(workspace_id: UUID, run_id: UUID, spec: ScientificSpecV1, fingerprint: str):
    """Select the full candidate domain independently of quality and numeric availability."""
    if spec.input.source_kind == "measurements":
        model, normalized = Measurement, MeasurementNormalized
        evidence = normalized.norm_metadata["scientific_unit_evidence"]
        review = model.measurement_metadata["scientific_unit_review"]
        reason = measurement_ineligibility_reason(
            model, normalized, catalogue_fingerprint=fingerprint
        )
        source = normalized.data_source_id
        canonical, source_unit = model.unit_id, normalized.original_unit_id
        value, native, timestamp = model.value_numeric, model.time_hours, model.ts_utc
        normalized_id, unit_resolution = normalized.id, normalized.unit_resolution
        raw_id, mapping_id = normalized.raw_measurement_id, normalized.metric_mapping_id
        reported_value, normalized_value = normalized.original_value, normalized.value_numeric
        sample_id, assay_method = cast(null(), model.id.type), cast(null(), String)
        join = model.__table__.outerjoin(
            normalized, normalized.id == model.normalized_measurement_id
        )
        job = model.ingestion_job_id
        projection = literal(False)
        nonnumeric = case(
            (model.value_text.is_not(None), "text"),
            (model.value_json.is_not(None), "json"),
            (model.binary_data.is_not(None), "binary"),
            else_=null(),
        )
        scope = [model.workspace_id == workspace_id, model.run_id == run_id]
    else:
        model = AssayResult
        evidence = model.result_metadata["scientific_unit_evidence"]
        review = model.result_metadata["scientific_unit_review"]
        reason = assay_ineligibility_reason(model, catalogue_fingerprint=fingerprint)
        source = model.data_source_id
        canonical = func.coalesce(
            model.canonical_unit_id,
            cast(evidence["canonical_unit_id"].astext, model.canonical_unit_id.type),
            cast(review["declared_canonical_unit_id"].astext, model.canonical_unit_id.type),
        )
        source_unit = model.unit_id
        value, native, timestamp = (
            model.canonical_value_numeric,
            Sample.sample_time_hours,
            Sample.sample_ts_utc,
        )
        normalized_id, unit_resolution = (
            cast(null(), model.id.type),
            evidence["unit_resolution"].astext,
        )
        raw_id, mapping_id = cast(null(), model.id.type), cast(null(), model.id.type)
        reported_value, normalized_value = model.value_numeric, model.canonical_value_numeric
        sample_id, assay_method = model.sample_id, model.method
        join = (
            model.__table__.join(Sample, Sample.id == model.sample_id)
            .join(Run, Run.id == model.run_id)
            .outerjoin(Acquisition, Acquisition.id == model.acquisition_id)
        )
        job = model.ingestion_job_id
        projection = model.measurement_id.is_not(None) | and_(
            Acquisition.source_kind == "timeseries",
            model.observation_origin["kind"].astext == "source_cell",
        )
        nonnumeric = case(
            (model.value_text.is_not(None), "text"),
            (model.value_json.is_not(None), "json"),
            else_=null(),
        )
        scope = [Run.workspace_id == workspace_id, model.run_id == run_id]
        if spec.input.assay_method is not None:
            scope.append(model.method == spec.input.assay_method)
    proof = func.jsonb_build_object(
        "origin",
        model.observation_origin,
        "evidence",
        evidence,
        "review",
        review,
        "value_text",
        model.value_text,
    )
    bounded, size = bounded_json(proof)
    origin = model.observation_origin
    source_origin = (
        and_(
            origin["kind"].astext == "source_cell",
            origin["data_source_id"].astext == cast(source, String),
            func.jsonb_typeof(origin["row_index"]) == "number",
            origin["row_index"].astext.op("~")("^[0-9]+$"),
            func.jsonb_typeof(origin["column_name"]) == "string",
            func.length(origin["column_name"].astext) > 0,
            origin.op("-")(array(["kind", "data_source_id", "row_index", "column_name"]))
            == cast(literal("{}"), JSONB),
        )
        if spec.input.source_kind == "measurements"
        else and_(
            origin["kind"].astext == "assay_result",
            origin["data_source_id"].astext == cast(source, String),
            origin["sample_id"].astext == cast(sample_id, String),
            origin["measurement_type_id"].astext == cast(model.measurement_type_id, String),
            origin.op("-")(array(["kind", "data_source_id", "sample_id", "measurement_type_id"]))
            == cast(literal("{}"), JSONB),
        )
    )
    manual_origin = and_(
        origin["kind"].astext == "manual_entry",
        source.is_(None),
        origin["entry_id"].astext.op("~")(
            "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
        ),
        origin.op("-")(array(["kind", "entry_id"])) == cast(literal("{}"), JSONB),
    )
    return (
        select(
            model.id.label("id"),
            model.acquisition_id.label("acquisition_id"),
            source.label("data_source_id"),
            source_unit.label("source_unit_id"),
            canonical.label("canonical_unit_id"),
            value.label("value"),
            native.label("native_time"),
            timestamp.label("timestamp"),
            model.quality.label("quality"),
            model.measurement_type_version.label("metric_version"),
            normalized_id.label("normalized_id"),
            raw_id.label("raw_measurement_id"),
            mapping_id.label("metric_mapping_id"),
            reported_value.label("reported_value"),
            normalized_value.label("normalized_value"),
            sample_id.label("sample_id"),
            assay_method.label("assay_method"),
            job.label("job_id"),
            unit_resolution.label("unit_resolution"),
            nonnumeric.label("nonnumeric_kind"),
            reason.label("unit_reason"),
            projection.label("projection"),
            (source_origin | manual_origin).label("origin_valid"),
            func.coalesce(origin, cast(literal("{}"), JSONB)).label("origin_order"),
            bounded.label("proof"),
            size.label("proof_size"),
        )
        .select_from(join)
        .where(*scope, model.measurement_type_id == spec.input.metric_id)
        .subquery()
    )


def eligibility(base, approval, unavailable: set[UUID], *, log_incompatible=()):
    """Choose one primary resolver exclusion before acquisition, quality and value reduction."""
    unit_ok = (
        (base.c.canonical_unit_id.is_(None) & base.c.source_unit_id.is_(None))
        if approval.dimensionless
        else (
            (base.c.canonical_unit_id == approval.canonical_unit_id)
            & base.c.source_unit_id.in_(approval.source_unit_ids)
        )
    )
    return case(
        (base.c.projection, "projection_alias"),
        (base.c.unit_reason.is_not(None), base.c.unit_reason),
        (unit_ok.is_not(True), "source_unit_not_approved"),
        (base.c.source_unit_id.in_(log_incompatible), "log_unit_incompatible"),
        (base.c.acquisition_id.is_(None), "acquisition_unresolved"),
        (base.c.origin_valid.is_not(True), "observation_origin_unresolved"),
        (base.c.data_source_id.in_(unavailable), "retained_source_unavailable"),
        else_=null(),
    )


def select_acquisition(
    db: Session, workspace_id: UUID, run_id: UUID, spec: ScientificSpecV1, base, reason
):
    """Count actual eligible identities without loading an unbounded identity list."""
    candidates = select(base.c.acquisition_id).where(reason.is_(None)).distinct().subquery()
    count = db.scalar(select(func.count()).select_from(candidates))
    selector = spec.input.acquisition_selection
    if selector.policy == "explicit_per_run:v1":
        binding = next((item for item in selector.bindings if item.run_id == run_id), None)
        if binding is None:
            return None, ReasonCode.ACQUISITION_BINDING_MISSING, count
        selected_id = binding.acquisition_id
    elif count == 0:
        return None, ReasonCode.ACQUISITION_NONE_ELIGIBLE, count
    elif count > 1:
        return None, ReasonCode.ACQUISITION_AMBIGUOUS, count
    else:
        selected_id = db.scalar(select(candidates.c.acquisition_id))
    native, size = bounded_json(Acquisition.native_origin)
    acquisition = db.execute(
        select(
            Acquisition.id,
            Acquisition.run_id,
            Acquisition.source_kind,
            Acquisition.identity_status,
            native.label("native_origin"),
            Acquisition.instrument_label,
            Acquisition.channel_label,
            Acquisition.technical_replicate_label,
            size.label("native_size"),
        ).where(
            Acquisition.id == selected_id,
            Acquisition.workspace_id == workspace_id,
            Acquisition.run_id == run_id,
        )
    ).one_or_none()
    if acquisition is None:
        raise workspace_not_found("Acquisition not found")
    if acquisition.native_size > MAX_RECORD_BYTES:
        raise RetainedStorageError("retained_record_limit")
    return AcquisitionRead.model_validate(acquisition), None, count


def _window_row(db, model, selector, run_id, label):
    columns = (
        (model.id, model.event_ts_utc)
        if label == "event"
        else (
            model.id,
            model.start_event_id,
            model.end_event_id,
            model.start_ts_utc,
            model.end_ts_utc,
            model.start_time_hours,
            model.end_time_hours,
        )
    )
    if selector.policy == "explicit_per_run:v1":
        binding = next((item for item in selector.bindings if item.run_id == run_id), None)
        if binding is None:
            return None, ReasonCode(f"{label}_binding_missing")
        identity = getattr(binding, f"{label}_id")
        row = db.execute(
            select(*columns).where(model.id == identity, model.run_id == run_id)
        ).one_or_none()
        if row is None:
            raise workspace_not_found("Window not found")
        return row, None
    rows = list(
        db.execute(
            select(*columns)
            .where(
                model.run_id == run_id,
                getattr(model, f"{label}_type") == getattr(selector, f"{label}_type"),
            )
            .order_by(model.id)
            .limit(2)
        )
    )
    if not rows:
        return None, ReasonCode(f"{label}_missing")
    if len(rows) > 1:
        return None, ReasonCode(f"{label}_repeated")
    return rows[0], None


def resolve_window(
    db: Session, run, acquisition: AcquisitionRead | None, spec: ScientificSpecV1
) -> RetainedWindow:
    """Map physical events to a proved run clock without borrowing upload timestamps."""
    window = spec.selection.window
    if window.kind == "all":
        return RetainedWindow(kind="all")
    if window.kind == "interval":
        return RetainedWindow(
            kind="interval", start_hours=window.start_hours, end_hours=window.end_hours
        )
    label = window.kind
    row, reason = _window_row(
        db, ProcessPhase if label == "phase" else RunEvent, getattr(window, label), run.id, label
    )
    if reason:
        return RetainedWindow(kind="unresolved", reason=reason)
    evidence = {
        "instance_id": str(row.id),
        "run_origin_ts_utc": run.origin_ts_utc.isoformat() if run.origin_ts_utc else None,
        "run_origin_kind": run.origin_kind,
    }
    if (
        acquisition is None
        or acquisition.native_origin.kind not in {"absolute_utc", "sample_collection"}
        or run.origin_ts_utc is None
    ):
        return RetainedWindow(
            kind="unresolved", reason=ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE, evidence=evidence
        )
    if label == "event":
        evidence["event_ts_utc"] = row.event_ts_utc.isoformat() if row.event_ts_utc else None
        if row.event_ts_utc is None:
            return RetainedWindow(
                kind="unresolved", reason=ReasonCode.EVENT_UNTIMED, evidence=evidence
            )
        return RetainedWindow(
            kind="event",
            instance_id=row.id,
            event_hours=(row.event_ts_utc - run.origin_ts_utc).total_seconds() / 3600,
            evidence=evidence,
        )
    coordinates = []
    for edge in ("start", "end"):
        timestamp = getattr(row, f"{edge}_ts_utc")
        hours = getattr(row, f"{edge}_time_hours")
        event_id = getattr(row, f"{edge}_event_id")
        evidence[f"{edge}_ts_utc"] = timestamp.isoformat() if timestamp else None
        evidence[f"{edge}_time_hours"] = RetainedNumber.encode(hours).model_dump(mode="json")
        evidence[f"{edge}_event_id"] = str(event_id) if event_id else None
        if event_id:
            event = db.execute(
                select(RunEvent.id, RunEvent.event_ts_utc).where(
                    RunEvent.id == event_id, RunEvent.run_id == run.id
                )
            ).one_or_none()
            if event is None:
                raise workspace_not_found("Window event not found")
            evidence[f"{edge}_event_ts_utc"] = (
                event.event_ts_utc.isoformat() if event.event_ts_utc else None
            )
            if event.event_ts_utc is None:
                return RetainedWindow(
                    kind="unresolved", reason=ReasonCode.PHASE_OPEN, evidence=evidence
                )
            if timestamp is not None and timestamp != event.event_ts_utc:
                return RetainedWindow(
                    kind="unresolved",
                    reason=ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE,
                    evidence=evidence,
                )
            timestamp = event.event_ts_utc
        actual = (timestamp - run.origin_ts_utc).total_seconds() / 3600 if timestamp else hours
        if actual is None:
            return RetainedWindow(
                kind="unresolved", reason=ReasonCode.PHASE_OPEN, evidence=evidence
            )
        if not math.isfinite(actual) or (
            hours is not None and timestamp is not None and actual != hours
        ):
            return RetainedWindow(
                kind="unresolved",
                reason=ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE,
                evidence=evidence,
            )
        coordinates.append(actual)
    if coordinates[0] > coordinates[1]:
        return RetainedWindow(
            kind="unresolved", reason=ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE, evidence=evidence
        )
    return RetainedWindow(
        kind="phase",
        instance_id=row.id,
        start_hours=coordinates[0],
        end_hours=coordinates[1],
        evidence=evidence,
    )


def output_reason(spec, approval, units, rate_relation=None):
    """Check output identity before converting any finite candidate."""
    basis = evaluator_input_basis(spec)
    if spec.calculation.method == "rate:v1":
        rate = matching_rate_approval(spec, approval)
        if rate is None or rate_relation is None:
            return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
        try:
            if rate_approval_error(rate, approval, rate_relation, units):
                return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
        except ValueError:
            return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    if basis.dimensionless:
        return None if approval.dimensionless else ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    target = units.get(basis.unit_id)
    canonical = units.get(approval.canonical_unit_id)
    if target is None or canonical is None:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    try:
        compatible = _chain_identity(canonical.id, units)[0] == _chain_identity(target.id, units)[0]
    except ValueError:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    return None if compatible else ReasonCode.OUTPUT_UNIT_INCOMPATIBLE


def observation_records(
    db: Session,
    base,
    reason,
    *,
    acquisition,
    context_unresolved: bool,
    spec,
    units,
    run,
    checkpoint: Callable[[], None],
) -> Iterator[RetainedObservation]:
    """Stream complete records in deterministic identity order with a bounded driver buffer."""
    basis = evaluator_input_basis(spec)
    statement = (
        select(
            *(column for column in base.c if column.key != "origin_order"),
            reason.label("exclusion"),
        )
        .order_by(base.c.origin_order, base.c.id)
        .execution_options(yield_per=1, stream_results=True)
    )
    with db.execute(statement) as cursor:
        for row in cursor.mappings():
            checkpoint()
            if row["proof_size"] > MAX_RECORD_BYTES:
                raise RetainedStorageError("retained_record_limit")
            proof = row["proof"]
            origin = None
            if proof["origin"] is not None:
                try:
                    origin = ORIGIN_ADAPTER.validate_python(proof["origin"])
                except ValidationError:
                    # origin_valid and ORIGIN_ADAPTER encode the same rule in SQL and in
                    # Python; disagreement means they have drifted and the snapshot is
                    # untrustworthy. A row origin_valid already rejected has an exclusion.
                    if row["origin_valid"]:
                        raise
            exclusion = row["exclusion"]
            if exclusion is None and origin is None:
                exclusion = "observation_origin_unresolved"
            if (
                exclusion is None
                and acquisition is not None
                and row["acquisition_id"] != acquisition.id
            ):
                exclusion = "acquisition_not_selected"
            if exclusion is None and context_unresolved:
                exclusion = "context_unconsumed"
            value = row["value"]
            converted = value
            overflow = False
            if (
                exclusion is None
                and value is not None
                and math.isfinite(value)
                and not basis.dimensionless
            ):
                try:
                    converted = normalize_value(
                        value, units[row["canonical_unit_id"]], units[basis.unit_id]
                    )
                except OverflowError:
                    overflow = True
            native = row["native_time"]
            evaluation_time = native
            if (
                acquisition
                and acquisition.native_origin.kind in {"absolute_utc", "sample_collection"}
                and spec.selection.window.kind in {"phase", "event"}
                and run.origin_ts_utc is not None
            ):
                if row["timestamp"] is not None:
                    evaluation_time = (row["timestamp"] - run.origin_ts_utc).total_seconds() / 3600
                elif acquisition.native_origin.kind == "absolute_utc":
                    evaluation_time = None
            yield RetainedObservation(
                observation_id=row["id"],
                acquisition_id=row["acquisition_id"],
                origin=origin,
                reported_value=RetainedNumber.encode(row["reported_value"]),
                normalized_value=RetainedNumber.encode(row["normalized_value"]),
                canonical_value=RetainedNumber.encode(value),
                output_value=None
                if exclusion
                else (
                    RetainedNumber(kind="overflow")
                    if overflow
                    else RetainedNumber.encode(converted)
                ),
                native_time_hours=RetainedNumber.encode(native),
                evaluation_time_hours=RetainedNumber.encode(evaluation_time),
                timestamp_utc=row["timestamp"],
                quality=row["quality"],
                nonnumeric_kind=row["nonnumeric_kind"],
                value_text=proof["value_text"],
                exclusion=exclusion,
                normalized_id=row["normalized_id"],
                raw_measurement_id=row["raw_measurement_id"],
                metric_mapping_id=row["metric_mapping_id"],
                sample_id=row["sample_id"],
                assay_method=row["assay_method"],
                ingestion_job_id=row["job_id"],
                data_source_id=row["data_source_id"],
                metric_version=row["metric_version"],
                source_unit_id=row["source_unit_id"],
                canonical_unit_id=row["canonical_unit_id"],
                unit_resolution=row["unit_resolution"],
                unit_evidence=proof["evidence"],
                unit_review=proof["review"],
            )
