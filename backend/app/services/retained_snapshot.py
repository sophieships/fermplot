"""Bounded coherent extraction and physical coordinate resolution for scalar inputs."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypedDict
from typing import cast as type_cast
from uuid import UUID

from pydantic import JsonValue, TypeAdapter, ValidationError
from sqlalchemy import (
    Row,
    Select,
    SQLColumnExpression,
    String,
    Subquery,
    and_,
    case,
    cast,
    func,
    literal,
    null,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.orm import Session, attributes
from sqlalchemy.sql.elements import Case
from sqlalchemy.sql.functions import Function

from app.core.authorization import workspace_not_found
from app.core.elapsed import elapsed_hours
from app.core.record_producers import OriginKind
from app.models.domain import (
    Acquisition,
    AssayResult,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Unit,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan, PilotMetricApproval, RateUnitPin
from app.schemas.retained_inputs import (
    ResolverReason,
    RetainedNumber,
    RetainedObservation,
    RetainedUnit,
    RetainedWindow,
)
from app.schemas.scientific_specs import ScientificSpecV1, evaluator_input_basis
from app.schemas.series import AcquisitionRead, ObservationOrigin
from app.services.catalogue_readiness import (
    CatalogueTooLarge,
    _chain_identity,
    load_bounded_catalogue,
    validate_pilot_catalogue,
)
from app.services.clock_alignment import alignment_evidence, source_alignment
from app.services.retained_reservation import text_bytes
from app.services.retained_storage import RetainedStorageError
from app.services.retained_windows import window_row
from app.services.scientific_catalog import scientific_catalog_fingerprint
from app.services.scientific_eligibility import RESULT_CENSORED, assay_ineligibility_reason
from app.services.scientific_methods import ReasonCode
from app.services.scientific_rate_units import (
    load_rate_units,
    matching_rate_approval,
    rate_approval_error,
)
from app.services.unit_conversion import normalize_value

MAX_RECORD_BYTES = 4 * 1024**2
MAX_CONTEXT_BYTES = 5 * 1024**2
ORIGIN_ADAPTER = TypeAdapter(ObservationOrigin)


def bounded_json(
    expression: SQLColumnExpression[JsonValue],
) -> tuple[Case[JsonValue | None], Function[int]]:
    """Reject oversized projected evidence before the driver can allocate its payload."""
    size = func.octet_length(cast(expression, String))
    return case((size <= MAX_RECORD_BYTES, expression), else_=null()), size


class _CatalogueEvidence(TypedDict):
    """Catalogue validation fields consumed by a retained snapshot."""

    plan_digest: str
    catalogue_digest: str
    definitions: dict[str, list[dict[str, object]]]


def catalogue(
    db: Session,
    plan: PilotCataloguePlan,
    metric_id: UUID,
) -> tuple[MeasurementType, PilotMetricApproval, dict[UUID, Unit], _CatalogueEvidence, str]:
    """Validate the complete approved catalogue after bounding its database representation."""
    try:
        definitions = load_bounded_catalogue(db, limit_bytes=MAX_CONTEXT_BYTES)
        rate_units = load_rate_units(db)
    except CatalogueTooLarge as exc:
        raise RetainedStorageError("retained_catalogue_limit") from exc
    report = validate_pilot_catalogue(plan, *definitions, rate_units=rate_units)
    metrics, units, *_ = definitions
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
    return (
        metric,
        approved,
        by_unit,
        type_cast(_CatalogueEvidence, report),
        scientific_catalog_fingerprint(db),
    )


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


def assay_query(
    workspace_id: UUID, run_id: UUID, spec: ScientificSpecV1, unit_fingerprints: dict[str, str]
) -> Subquery:
    """Select every assay result of the metric independently of quality and numeric availability."""
    model = AssayResult
    evidence = model.result_metadata["scientific_unit_evidence"]
    review = model.result_metadata["scientific_unit_review"]
    source = model.data_source_id
    canonical = func.coalesce(
        model.canonical_unit_id,
        cast(evidence["canonical_unit_id"].astext, model.canonical_unit_id.type),
        cast(review["declared_canonical_unit_id"].astext, model.canonical_unit_id.type),
    )
    join = (
        model.__table__.join(Sample, Sample.id == model.sample_id)
        .join(Run, Run.id == model.run_id)
        .outerjoin(Acquisition, Acquisition.id == model.acquisition_id)
    )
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
    source_origin = and_(
        origin["kind"].astext == "assay_result",
        origin["data_source_id"].astext == cast(source, String),
        origin["sample_id"].astext == cast(model.sample_id, String),
        origin["measurement_type_id"].astext == cast(model.measurement_type_id, String),
        origin.op("-")(array(["kind", "data_source_id", "sample_id", "measurement_type_id"]))
        == cast(literal("{}"), JSONB),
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
            model.id.label("assay_result_id"),
            model.acquisition_id.label("acquisition_id"),
            source.label("data_source_id"),
            model.unit_id.label("source_unit_id"),
            canonical.label("canonical_unit_id"),
            model.canonical_value_numeric.label("value"),
            Sample.sample_time_hours.label("native_time"),
            Sample.sample_ts_utc.label("timestamp"),
            model.quality.label("quality"),
            model.measurement_type_version.label("metric_version"),
            model.value_numeric.label("reported_value"),
            model.censoring.label("censoring"),
            model.canonical_value_numeric.label("normalized_value"),
            model.sample_id.label("sample_id"),
            model.method.label("assay_method"),
            model.ingestion_job_id.label("job_id"),
            evidence["unit_resolution"].astext.label("unit_resolution"),
            nonnumeric.label("nonnumeric_kind"),
            assay_ineligibility_reason(model, unit_fingerprints=unit_fingerprints).label(
                "unit_reason"
            ),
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


def eligibility(
    base: Subquery,
    approval: PilotMetricApproval,
    unavailable: set[UUID],
    *,
    log_incompatible: tuple[UUID, ...] = (),
) -> Case[str | None]:
    """Choose one primary resolver exclusion before acquisition, quality and value reduction."""
    source_ok = base.c.source_unit_id.in_(approval.source_unit_ids)
    if approval.absent_unit == "adopt_canonical":
        source_ok = source_ok | base.c.source_unit_id.is_(None)
    unit_ok = (base.c.canonical_unit_id == approval.canonical_unit_id) & source_ok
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
    db: Session,
    workspace_id: UUID,
    run_id: UUID,
    spec: ScientificSpecV1,
    count: int,
    sole: UUID | None,
) -> tuple[AcquisitionRead | None, ReasonCode | None, int]:
    """Choose the acquisition from the ``count`` that hold an admitted observation."""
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
        selected_id = sole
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
        raise workspace_not_found()
    if acquisition.native_size > MAX_RECORD_BYTES:
        raise RetainedStorageError("retained_record_limit")
    return AcquisitionRead.model_validate(acquisition), None, count


def resolve_window(
    db: Session,
    run: Row[tuple[UUID, int, datetime | None, OriginKind | None]],
    acquisition: AcquisitionRead | None,
    spec: ScientificSpecV1,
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
    row, reason = window_row(
        db, ProcessPhase if label == "phase" else RunEvent, getattr(window, label), run.id, label
    )
    if reason:
        return RetainedWindow(kind="unresolved", reason=reason)
    row = type_cast(Row[tuple[object, ...]], row)
    evidence: dict[str, JsonValue] = {
        "instance_id": str(row.id),
        "run_origin_ts_utc": run.origin_ts_utc.isoformat() if run.origin_ts_utc else None,
        "run_origin_kind": run.origin_kind,
    }

    def incompatible() -> RetainedWindow:
        return RetainedWindow(
            kind="unresolved", reason=ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE, evidence=evidence
        )

    frame = acquisition.native_origin if acquisition is not None else None
    if frame is not None and frame.kind in {"absolute_utc", "sample_collection"}:
        instant_origin = run.origin_ts_utc
        if instant_origin is None:
            return incompatible()
    elif frame is not None and frame.kind == "source_relative":
        alignment = source_alignment(db, run.id, frame.data_source_id)
        if alignment is None:
            return incompatible()
        evidence["clock_alignment"] = alignment_evidence(alignment)
        # A derived origin moves when an earlier timestamped file arrives, so it cannot
        # place an instant on the aligned source's clock.
        instant_origin = run.origin_ts_utc if run.origin_kind == "declared" else None
    else:
        return incompatible()
    if label == "event":
        evidence["event_ts_utc"] = row.event_ts_utc.isoformat() if row.event_ts_utc else None
        if row.event_ts_utc is None:
            return RetainedWindow(
                kind="unresolved", reason=ReasonCode.EVENT_UNTIMED, evidence=evidence
            )
        if instant_origin is None:
            return incompatible()
        return RetainedWindow(
            kind="event",
            instance_id=row.id,
            event_hours=elapsed_hours(row.event_ts_utc, instant_origin),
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
                raise workspace_not_found()
            evidence[f"{edge}_event_ts_utc"] = (
                event.event_ts_utc.isoformat() if event.event_ts_utc else None
            )
            if event.event_ts_utc is None:
                return RetainedWindow(
                    kind="unresolved", reason=ReasonCode.PHASE_OPEN, evidence=evidence
                )
            if timestamp is not None and timestamp != event.event_ts_utc:
                return incompatible()
            timestamp = event.event_ts_utc
        if timestamp is None:
            actual = hours
        elif instant_origin is None:
            return incompatible()
        else:
            actual = elapsed_hours(timestamp, instant_origin)
        if actual is None:
            return RetainedWindow(
                kind="unresolved", reason=ReasonCode.PHASE_OPEN, evidence=evidence
            )
        if not math.isfinite(actual) or (
            hours is not None and timestamp is not None and actual != hours
        ):
            return incompatible()
        coordinates.append(actual)
    if coordinates[0] > coordinates[1]:
        return incompatible()
    return RetainedWindow(
        kind="phase",
        instance_id=row.id,
        start_hours=coordinates[0],
        end_hours=coordinates[1],
        evidence=evidence,
    )


def output_reason(
    spec: ScientificSpecV1,
    approval: PilotMetricApproval,
    units: dict[UUID, Unit],
    rate_relation: RateUnitPin | None = None,
) -> ReasonCode | None:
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
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    target = units.get(basis.unit_id)
    canonical = units.get(approval.canonical_unit_id)
    if target is None or canonical is None:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    try:
        compatible = _chain_identity(canonical.id, units)[0] == _chain_identity(target.id, units)[0]
    except ValueError:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    return None if compatible else ReasonCode.OUTPUT_UNIT_INCOMPATIBLE


@dataclass(frozen=True)
class RecordContext:
    """What every observation of one snapshot is resolved against."""

    acquisition: AcquisitionRead | None
    context_unresolved: bool
    spec: ScientificSpecV1
    units: dict
    run: Any
    checkpoint: Callable[[], None]

    def record(
        self,
        *,
        exclusion: ResolverReason | None,
        origin: ObservationOrigin | None,
        value: float | None,
        native: float | None,
        timestamp: datetime | None,
        censored: bool,
        **fields: Any,
    ) -> RetainedObservation:
        """Complete one observation with its last exclusions, output value and evaluation time.

        A censored result still counts towards its acquisition's eligibility, as numeric
        availability never chooses an acquisition, so it is withheld only here, last.
        """
        if exclusion is None and origin is None:
            exclusion = "observation_origin_unresolved"
        if (
            exclusion is None
            and self.acquisition is not None
            and fields["acquisition_id"] != self.acquisition.id
        ):
            exclusion = "acquisition_not_selected"
        if exclusion is None and self.context_unresolved:
            exclusion = "context_unconsumed"
        if exclusion is None and censored:
            exclusion = RESULT_CENSORED
        basis = evaluator_input_basis(self.spec)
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
                    value, self.units[fields["canonical_unit_id"]], self.units[basis.unit_id]
                )
            except OverflowError:
                overflow = True
        evaluation_time = native
        frame = self.acquisition.native_origin.kind if self.acquisition else None
        if (
            frame in {"absolute_utc", "sample_collection"}
            and self.spec.selection.window.kind in {"phase", "event"}
            and self.run.origin_ts_utc is not None
        ):
            if timestamp is not None:
                evaluation_time = elapsed_hours(timestamp, self.run.origin_ts_utc)
            elif frame == "absolute_utc":
                evaluation_time = None
        return RetainedObservation(
            origin=origin,
            canonical_value=RetainedNumber.encode(value),
            output_value=None
            if exclusion
            else (
                RetainedNumber(kind="overflow") if overflow else RetainedNumber.encode(converted)
            ),
            native_time_hours=RetainedNumber.encode(native),
            evaluation_time_hours=RetainedNumber.encode(evaluation_time),
            timestamp_utc=timestamp,
            exclusion=exclusion,
            **fields,
        )


class AssayInputs:
    """The assay results of one run's metric, selected and excluded in SQL."""

    def __init__(
        self,
        db: Session,
        workspace_id: UUID,
        run_id: UUID,
        spec: ScientificSpecV1,
        unit_fingerprints: dict[str, str],
    ) -> None:
        self._db = db
        self._base = assay_query(workspace_id, run_id, spec, unit_fingerprints)
        self._reason = null()

    def source_ids(self, limit: int) -> list[UUID]:
        """Return the data sources the results come from, in order, at most ``limit``."""
        column = self._base.c.data_source_id
        return list(
            self._db.scalars(
                select(column).where(column.is_not(None)).distinct().order_by(column).limit(limit)
            )
        )

    def acquisition_ids(self) -> Select[tuple[UUID | None]]:
        """Select the acquisitions the results belong to."""
        column = self._base.c.acquisition_id
        return select(column).where(column.is_not(None)).distinct()

    def mapping_ids(self) -> tuple[UUID, ...]:
        """Name no metric mapping: an assay result is not normalized by one."""
        return ()

    def exceeds(self, limit: int) -> bool:
        """Whether there are more than ``limit`` results, counted before any is read."""
        bounded = select(self._base.c.assay_result_id).limit(limit + 1).subquery()
        return self._db.execute(select(func.count()).select_from(bounded)).scalar_one() > limit

    def retained_size(self) -> tuple[int, int]:
        """Return the result count and the database bytes of what varies between their records."""
        base = self._base
        varying = (
            base.c.proof_size + text_bytes(base.c.assay_method) + text_bytes(base.c.unit_resolution)
        )
        results, size = self._db.execute(
            select(func.count(), func.coalesce(func.sum(varying), 0)).select_from(base)
        ).one()
        return int(results), int(size)

    def exclude(
        self,
        approval: PilotMetricApproval,
        unavailable: set[UUID],
        log_incompatible: tuple[UUID, ...] = (),
    ) -> None:
        """Choose each result's primary resolver exclusion."""
        self._reason = eligibility(
            self._base, approval, unavailable, log_incompatible=log_incompatible
        )

    def eligible_acquisitions(self) -> tuple[int, UUID | None]:
        """Count the acquisitions holding an admitted result, and name the only one."""
        candidates = (
            select(self._base.c.acquisition_id).where(self._reason.is_(None)).distinct().subquery()
        )
        count = self._db.execute(select(func.count()).select_from(candidates)).scalar_one()
        sole = self._db.scalar(select(candidates.c.acquisition_id)) if count == 1 else None
        return count, sole

    def records(self, context: RecordContext) -> Iterator[RetainedObservation]:
        """Stream complete records in origin order with a bounded driver buffer."""
        base = self._base
        statement = (
            select(
                *(column for column in base.c if column.key != "origin_order"),
                self._reason.label("exclusion"),
            )
            .order_by(base.c.origin_order, base.c.assay_result_id)
            .execution_options(yield_per=1, stream_results=True)
        )
        with self._db.execute(statement) as cursor:
            for row in cursor:
                context.checkpoint()
                if row.proof_size > MAX_RECORD_BYTES:
                    raise RetainedStorageError("retained_record_limit")
                proof = row.proof
                origin = None
                if proof["origin"] is not None:
                    try:
                        origin = ORIGIN_ADAPTER.validate_python(proof["origin"])
                    except ValidationError:
                        # origin_valid and ORIGIN_ADAPTER encode the same rule in SQL and in
                        # Python; disagreement means they have drifted and the snapshot is
                        # untrustworthy. A row origin_valid already rejected has an exclusion.
                        if row.origin_valid:
                            raise
                yield context.record(
                    exclusion=row.exclusion,
                    origin=origin,
                    value=row.value,
                    native=row.native_time,
                    timestamp=row.timestamp,
                    censored=row.censoring is not None,
                    assay_result_id=row.assay_result_id,
                    acquisition_id=row.acquisition_id,
                    reported_value=RetainedNumber.encode(row.reported_value),
                    normalized_value=RetainedNumber.encode(row.normalized_value),
                    quality=row.quality,
                    nonnumeric_kind=row.nonnumeric_kind,
                    value_text=proof["value_text"],
                    metric_mapping_id=None,
                    sample_id=row.sample_id,
                    assay_method=row.assay_method,
                    ingestion_job_id=row.job_id,
                    data_source_id=row.data_source_id,
                    metric_version=row.metric_version,
                    source_unit_id=row.source_unit_id,
                    canonical_unit_id=row.canonical_unit_id,
                    unit_resolution=row.unit_resolution,
                    unit_evidence=proof["evidence"],
                    unit_review=proof["review"],
                )
