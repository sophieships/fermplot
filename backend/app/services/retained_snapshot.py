"""Bounded coherent extraction and physical coordinate resolution for scalar inputs."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Any, TypedDict
from typing import cast as type_cast
from uuid import UUID

from pydantic import JsonValue, TypeAdapter
from sqlalchemy import (
    Row,
    SQLColumnExpression,
    String,
    Subquery,
    case,
    cast,
    func,
    null,
    select,
)
from sqlalchemy.orm import Session, attributes
from sqlalchemy.sql.elements import Case
from sqlalchemy.sql.functions import Function

from app.core.authorization import workspace_not_found
from app.core.elapsed import elapsed_hours
from app.models.domain import (
    Acquisition,
    MeasurementType,
    ProcessPhase,
    RunEvent,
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
from app.schemas.scientific_specs import (
    EventSpanWindow,
    EventWindow,
    ScientificSpecV1,
    TiterPartner,
    Window,
    evaluator_input_basis,
)
from app.schemas.series import AcquisitionRead, ObservationOrigin
from app.services.catalogue_readiness import (
    CatalogueTooLarge,
    _chain_identity,
    load_bounded_catalogue,
    validate_pilot_catalogue,
)
from app.services.clock_alignment import alignment_evidence, source_alignment
from app.services.retained_storage import RetainedStorageError
from app.services.retained_windows import window_row
from app.services.scientific_catalog import scientific_catalog_fingerprint
from app.services.scientific_eligibility import RESULT_CENSORED
from app.services.scientific_methods import ReasonCode
from app.services.scientific_rate_units import (
    load_rate_units,
    matching_rate_approval,
    rate_approval_error,
)
from app.services.unit_conversion import normalize_value, units_share_dimension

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
    run: Row,
    acquisition: AcquisitionRead | None,
    window: Window,
) -> RetainedWindow:
    """Map physical events to a proved run clock without borrowing upload timestamps."""
    if window.kind == "all":
        return RetainedWindow(kind="all")
    if window.kind == "interval":
        return RetainedWindow(
            kind="interval", start_hours=window.start_hours, end_hours=window.end_hours
        )
    if window.kind == "event_span":
        return _resolve_event_span(db, run, acquisition, window)
    label = window.kind
    if (
        window.kind == "event"
        and window.event.policy == "unique_event_kind:v1"
        and window.event.event_kind == "final_harvest"
        and run.operation_mode == "continuous"
    ):
        return RetainedWindow(kind="unresolved", reason=ReasonCode.HARVEST_CONTINUOUS_RUN)
    row, reason = window_row(
        db, ProcessPhase if label == "phase" else RunEvent, getattr(window, label), run.id, label
    )
    if reason:
        return RetainedWindow(kind="unresolved", reason=reason)
    row = type_cast(Row[tuple[object, ...]], row)
    if (
        label == "event"
        and run.operation_mode == "continuous"
        and row.event_kind == "final_harvest"
    ):
        return RetainedWindow(kind="unresolved", reason=ReasonCode.HARVEST_CONTINUOUS_RUN)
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


def _resolve_event_span(
    db: Session, run: Row, acquisition: AcquisitionRead | None, window: EventSpanWindow
) -> RetainedWindow:
    start = resolve_window(db, run, acquisition, EventWindow(kind="event", event=window.start))
    if start.kind == "unresolved":
        return start
    end = resolve_window(db, run, acquisition, EventWindow(kind="event", event=window.end))
    if end.kind == "unresolved":
        return end
    assert start.event_hours is not None and end.event_hours is not None
    evidence = {"start": start.evidence, "end": end.evidence}
    if end.event_hours < start.event_hours:
        return RetainedWindow(
            kind="unresolved", reason=ReasonCode.EVENT_SPAN_REVERSED, evidence=evidence
        )
    return RetainedWindow(
        kind="event_span",
        start_hours=start.event_hours,
        end_hours=end.event_hours,
        evidence=evidence,
    )


def output_reason(
    spec: ScientificSpecV1,
    approval: PilotMetricApproval,
    units: dict[UUID, Unit],
    rate_relation: RateUnitPin | None = None,
    *,
    metric: MeasurementType,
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
    titer = spec.input.titer_basis
    if titer is not None and metric.quantity_kind != titer:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    if titer in {"concentration", "cell_content", "mass_fraction"}:
        mass_unit = titer_unit(units, "g/L")
        reference = (
            mass_unit
            if titer == "concentration"
            else titer_unit(units, "g/g" if titer == "cell_content" else "wt%")
        )
        if (
            mass_unit is None
            or reference is None
            or not units_share_dimension(canonical, reference)
        ):
            return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
        canonical = mass_unit
    if titer == "active_titer" and canonical.unit_type not in {
        "catalytic_activity_concentration",
        "activity_concentration",
    }:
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
        titer_partner: TiterPartner | None = fields.pop("titer_partner", None)
        converted = value
        overflow = False
        if (
            exclusion is None
            and value is not None
            and math.isfinite(value)
            and not basis.dimensionless
        ):
            if titer_partner is None and self.spec.input.density_kg_per_l is not None:
                titer_partner = TiterPartner(
                    sample_id=fields["sample_id"],
                    sample_code=None,
                    value=self.spec.input.density_kg_per_l,
                )
            try:
                factor = None
                if titer_partner is not None and titer_partner.value is not None:
                    scale = 10 if self.spec.input.titer_basis == "mass_fraction" else 1
                    factor = Fraction(titer_partner.value) * scale
                if titer_partner is None or factor is not None:
                    converted = normalize_value(
                        value,
                        self.units[fields["canonical_unit_id"]],
                        self.units[basis.unit_id],
                        root_factor=factor,
                    )
            except OverflowError:
                overflow = True
        evaluation_time = native
        frame = self.acquisition.native_origin.kind if self.acquisition else None
        if (
            frame in {"absolute_utc", "sample_collection"}
            and self.spec.selection.window.kind in {"phase", "event", "event_span"}
            and self.run.origin_ts_utc is not None
        ):
            if timestamp is not None:
                evaluation_time = elapsed_hours(timestamp, self.run.origin_ts_utc)
            elif frame == "absolute_utc":
                evaluation_time = None
        return RetainedObservation(
            origin=origin,
            canonical_value=RetainedNumber.encode(value),
            titer_partner=titer_partner,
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


def titer_unit(units: dict[UUID, Unit], symbol: str) -> Unit | None:
    """Find the catalogue reference unit used by a titer conversion."""
    return next((unit for unit in units.values() if unit.symbol == symbol), None)
