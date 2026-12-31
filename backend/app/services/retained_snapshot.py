"""Bounded coherent extraction and physical coordinate resolution for scalar inputs."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Any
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
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Case
from sqlalchemy.sql.functions import Function

from app.auth import workspace_not_found
from app.core.assay_rows import Censoring
from app.core.elapsed import elapsed_hours
from app.core.quantity_kinds import PAIRED_TITER_SOURCE_UNITS, TITER_MASS_CONCENTRATION_UNIT
from app.core.record_producers import OriginKind
from app.models.domain import (
    Acquisition,
    MeasurementType,
    ProcessPhase,
    RunEvent,
    Unit,
)
from app.schemas.catalogue_readiness import PilotMetricApproval, RateUnitPin
from app.schemas.retained_inputs import ResolverReason, RetainedObservation, RetainedWindow
from app.schemas.retained_numbers import RetainedNumber
from app.schemas.scientific_specs import (
    EventSpanWindow,
    EventWindow,
    ScientificSpecV1,
    SpecInput,
    SpecOutput,
    SpecSelection,
    TiterPartner,
    Window,
    evaluator_input_basis,
)
from app.schemas.series import AcquisitionRead, ObservationOrigin
from app.services.balance_clock import balance_hours
from app.services.catalogue_validation import chain_identity
from app.services.clock_alignment import alignment_evidence, source_alignment
from app.services.retained_storage import RetainedStorageError
from app.services.retained_windows import window_row
from app.services.scientific_eligibility import RESULT_CENSORED
from app.services.scientific_methods import ReasonCode
from app.services.scientific_rate_units import (
    matching_rate_approval,
    rate_approval_error,
)
from app.services.unit_conversion import normalize_value, units_share_dimension

MAX_RECORD_BYTES = 4 * 1024**2
_RUN_CLOCKS = {"absolute_utc", "sample_collection", "manual_entry"}
ORIGIN_ADAPTER = TypeAdapter(ObservationOrigin)


@dataclass(frozen=True, slots=True)
class RetainedInputView:
    """One named balance input through the retained acquisition and conversion boundary."""

    key: str
    input: SpecInput
    selection: SpecSelection
    basis: SpecOutput
    root_factor: Fraction | None = None
    allow_left_censored: bool = False
    review_product_limits: bool = False


type InputView = ScientificSpecV1 | RetainedInputView
type _RunRow = Row[UUID, int, datetime | None, OriginKind | None, str | None]


def bounded_json(
    expression: SQLColumnExpression[JsonValue],
) -> tuple[Case[JsonValue | None], Function[int]]:
    """Reject oversized projected evidence before the driver can allocate its payload."""
    size = func.octet_length(cast(expression, String))
    return case((size <= MAX_RECORD_BYTES, expression), else_=null()), size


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
        (base.c.import_gap, "import_gap"),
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
    spec: InputView,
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
    run: _RunRow,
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
    if reason is not None:
        return RetainedWindow(kind="unresolved", reason=reason)
    row = type_cast(Row[*tuple[object, ...]], row)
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
    if frame is not None and frame.kind in _RUN_CLOCKS:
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
    db: Session, run: _RunRow, acquisition: AcquisitionRead | None, window: EventSpanWindow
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
    spec: InputView,
    approval: PilotMetricApproval,
    units: dict[UUID, Unit],
    rate_relation: RateUnitPin | None = None,
    *,
    metric: MeasurementType,
) -> ReasonCode | None:
    """Check output identity before converting any finite candidate."""
    balance = isinstance(spec, RetainedInputView)
    basis = spec.basis if balance else evaluator_input_basis(spec)
    if not balance and spec.calculation.method == "rate:v1":
        rate = matching_rate_approval(spec, approval)
        if rate is None or rate_relation is None:
            return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
        try:
            if rate_approval_error(rate, approval, rate_relation, units) is not None:
                return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
        except ValueError:
            return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    if basis.dimensionless:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    target = units.get(basis.unit_id)
    canonical = units.get(approval.canonical_unit_id)
    if target is None or canonical is None:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    if balance and spec.root_factor is not None:
        return None
    titer = None if balance else spec.input.titer_basis
    if titer is not None and metric.quantity_kind != titer:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    if titer in {"concentration", "cell_content", "mass_fraction"}:
        mass_unit = titer_unit(units, TITER_MASS_CONCENTRATION_UNIT)
        reference = (
            mass_unit
            if titer == "concentration"
            else titer_unit(units, PAIRED_TITER_SOURCE_UNITS[titer])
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
        compatible = chain_identity(canonical.id, units)[0] == chain_identity(target.id, units)[0]
    except ValueError:
        return ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    return None if compatible else ReasonCode.OUTPUT_UNIT_INCOMPATIBLE


@dataclass(frozen=True)
class RecordContext:
    """What every observation of one snapshot is resolved against."""

    acquisition: AcquisitionRead | None
    context_unresolved: bool
    spec: InputView
    units: dict[UUID, Unit]
    run: _RunRow
    checkpoint: Callable[[], None]

    def record(
        self,
        *,
        exclusion: ResolverReason | None,
        origin: ObservationOrigin | None,
        value: float | None,
        native: float | None,
        timestamp: datetime | None,
        censoring: Censoring | None = None,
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
        balance = isinstance(self.spec, RetainedInputView)
        balance_censoring = balance and (
            self.spec.review_product_limits
            or (self.spec.allow_left_censored and censoring == "left")
        )
        if exclusion is None and censoring is not None and not balance_censoring:
            exclusion = RESULT_CENSORED
        scalar_censoring = not balance and exclusion == RESULT_CENSORED
        basis = self.spec.basis if balance else evaluator_input_basis(self.spec)
        titer_partner: TiterPartner | None = fields.pop("titer_partner", None)
        converted = value
        overflow = False
        if (
            (exclusion is None or scalar_censoring)
            and value is not None
            and math.isfinite(value)
            and basis.unit_id is not None
        ):
            if (
                not balance
                and titer_partner is None
                and self.spec.input.density_kg_per_l is not None
            ):
                titer_partner = TiterPartner(
                    sample_id=fields["sample_id"],
                    sample_code=None,
                    value=self.spec.input.density_kg_per_l,
                )
            try:
                factor = self.spec.root_factor if balance else None
                if titer_partner is not None and titer_partner.value is not None:
                    scale = (
                        10 if not balance and self.spec.input.titer_basis == "mass_fraction" else 1
                    )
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
        if balance:
            physical = frame in _RUN_CLOCKS
            origin_ts = self.run.origin_ts_utc if physical else None
            evaluation_time = balance_hours(native, timestamp, origin_ts)
            fields["input_key"] = self.spec.key
        elif (
            frame in _RUN_CLOCKS
            and self.spec.selection.window.kind in {"phase", "event", "event_span"}
            and self.run.origin_ts_utc is not None
        ):
            if timestamp is not None:
                evaluation_time = elapsed_hours(timestamp, self.run.origin_ts_utc)
            elif frame == "absolute_utc":
                evaluation_time = None
        converted_value = None
        if exclusion is None or scalar_censoring:
            if scalar_censoring and titer_partner is not None and titer_partner.value is None:
                converted = None
            converted_value = (
                RetainedNumber(kind="overflow") if overflow else RetainedNumber.encode(converted)
            )
        return RetainedObservation(
            origin=origin,
            canonical_value=RetainedNumber.encode(value),
            titer_partner=titer_partner,
            output_value=converted_value if exclusion is None else None,
            censoring=censoring,
            censoring_limit=converted_value if scalar_censoring else None,
            native_time_hours=RetainedNumber.encode(native),
            evaluation_time_hours=RetainedNumber.encode(evaluation_time),
            timestamp_utc=timestamp,
            exclusion=exclusion,
            **fields,
        )


def titer_unit(units: dict[UUID, Unit], symbol: str) -> Unit | None:
    """Find the catalogue reference unit used by a titer conversion."""
    return next((unit for unit in units.values() if unit.symbol == symbol), None)
