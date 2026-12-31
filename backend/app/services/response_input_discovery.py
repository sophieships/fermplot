"""Discover bounded recorded response-input metadata without observation reads."""

import json
from collections.abc import Sequence
from typing import Literal, TypedDict, Unpack
from typing import cast as type_cast
from uuid import UUID

from pydantic import BaseModel, JsonValue
from sqlalchemy import (
    Select,
    SQLColumnExpression,
    Text,
    and_,
    case,
    cast,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.orm import Session

from app.core.listing import escape_like
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    Acquisition,
    AcquisitionSourceSegment,
    DataSource,
    Experiment,
    ExperimentReferenceRun,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
)
from app.models.run_events import event_order
from app.schemas.response_input_discovery import (
    DiscoverySelection,
    ResponseAcquisition,
    ResponseAcquisitionPage,
    ResponseEvent,
    ResponseEventPage,
    ResponseInputContext,
    ResponseInputRun,
    ResponseInputRunPage,
    ResponseInputStudy,
    ResponsePhase,
    ResponsePhasePage,
    ResponseRateChoice,
    RunAcquisitionPage,
    SelectedMetric,
    SelectedMetricsRead,
)
from app.services.event_anchors import event_type_matches
from app.services.pilot_catalogue_plans import changed_plan_rows, registered_plan
from app.services.pilot_plan_selection import active_plan
from app.services.scientific_catalog import read_catalog_epoch
from app.services.scientific_rate_units import load_rate_units

METADATA_BYTES = 256 * 1024


def _study(db: Session, workspace_id: UUID, experiment_id: UUID) -> ResponseInputStudy:
    row = (
        db.execute(
            select(
                Experiment.id.label("experiment_id"),
                cast(Experiment.record_revision, Text).label("record_revision"),
                cast(Experiment.context_revision, Text).label("context_revision"),
            ).where(Experiment.workspace_id == workspace_id, Experiment.id == experiment_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotVisible()
    return ResponseInputStudy.model_validate(dict(row))


type _RunColumns = tuple[UUID, str, str, str, str, UUID | None, str | None]


def _run_query(workspace_id: UUID, experiment_id: UUID) -> Select[Unpack[_RunColumns]]:
    reference = ExperimentReferenceRun
    query = (
        select(
            Run.id,
            Run.name,
            cast(Run.data_revision, Text).label("data_revision"),
            Run.status,
            case(
                (Run.experiment_id == experiment_id, literal("home")), else_=literal("reference")
            ).label("membership"),
            reference.id.label("reference_id"),
            reference.label.label("reference_label"),
        )
        .outerjoin(
            reference,
            and_(
                reference.workspace_id == workspace_id,
                reference.experiment_id == experiment_id,
                reference.run_id == Run.id,
                reference.removed_at.is_(None),
            ),
        )
        .where(Run.workspace_id == workspace_id)
    )
    return type_cast(Select[Unpack[_RunColumns]], query)


def _context(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    run_id: UUID,
    as_reference: bool,
) -> ResponseInputContext:
    study = _study(db, workspace_id, experiment_id)
    query = _run_query(workspace_id, experiment_id).where(Run.id == run_id)
    if as_reference:
        query = query.where(ExperimentReferenceRun.id.is_not(None))
    else:
        query = query.where(Run.experiment_id == experiment_id)
    row = db.execute(query).mappings().first()
    if row is None:
        raise NotVisible()
    return ResponseInputContext(study=study, run=ResponseInputRun.model_validate(dict(row)))


def _bounded_records[*Columns](
    db: Session,
    statement: Select[*Columns],
    *,
    overhead: int,
    expected_count: int | None = None,
    missing_code: str = "not_found",
) -> list[dict[str, object]]:
    projected = statement.subquery()
    count, size = db.execute(
        select(
            func.count(),
            func.coalesce(
                func.sum(func.octet_length(cast(func.to_jsonb(projected.table_valued()), Text))), 0
            ),
        ).select_from(projected)
    ).one()
    if expected_count is not None and count != expected_count:
        raise Refusal(RefusalKind.NOT_FOUND, missing_code, headers=NO_STORE)
    if size + overhead + max(count - 1, 0) > METADATA_BYTES:
        raise Refusal(RefusalKind.TOO_LARGE, "response_input_metadata_too_large", headers=NO_STORE)
    return [dict(row) for row in db.execute(statement).mappings()]


class _PageFields(TypedDict):
    """Shared arguments for the metadata pages."""

    total: int
    limit: int
    offset: int
    selection_mode: Literal["page", "explicit"]


def _page[*Columns](
    db: Session,
    query: Select[*Columns],
    identity: SQLColumnExpression[UUID],
    selection: DiscoverySelection,
    envelope: dict[str, JsonValue],
) -> tuple[_PageFields, list[dict[str, object]]]:
    total = db.execute(
        select(func.count()).select_from(query.order_by(None).subquery())
    ).scalar_one()
    fields = _PageFields(
        total=total,
        limit=selection.limit,
        offset=selection.offset,
        selection_mode="page",
    )
    if selection.ids is not None:
        query = query.where(identity.in_(selection.ids))
        fields.update(limit=len(selection.ids), offset=0, selection_mode="explicit")
    else:
        query = query.offset(selection.offset).limit(selection.limit)
    # Reserve the actual envelope plus the longest concrete row-family key before hydration.
    overhead = len(json.dumps({**fields, **envelope, "acquisitions": []}).encode())
    rows = _bounded_records(
        db,
        query,
        overhead=overhead,
        expected_count=len(selection.ids) if selection.ids is not None else None,
    )
    if selection.ids is not None:
        by_id = {row["id"]: row for row in rows}
        rows = [by_id[identity] for identity in selection.ids]
    return fields, rows


def _finish[Model: BaseModel](payload: Model) -> Model:
    if len(payload.model_dump_json().encode()) > METADATA_BYTES:
        raise Refusal(RefusalKind.TOO_LARGE, "response_input_metadata_too_large", headers=NO_STORE)
    return payload


def _search[*Columns](
    query: Select[*Columns],
    value: str | None,
    columns: Sequence[SQLColumnExpression[str | None]],
) -> Select[*Columns]:
    if value is None:
        return query
    pattern = f"%{escape_like(value)}%"
    return query.where(or_(*(column.ilike(pattern, escape="\\") for column in columns)))


def list_input_runs(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: DiscoverySelection,
    *,
    include_references: bool = False,
    include_archived: bool = False,
    search: str | None = None,
) -> ResponseInputRunPage:
    """List current member labels without calculating missing run durations."""
    study = _study(db, workspace_id, experiment_id)
    query = _run_query(workspace_id, experiment_id)
    scope = Run.experiment_id == experiment_id
    if include_references:
        scope = or_(scope, ExperimentReferenceRun.id.is_not(None))
    query = query.where(scope)
    if not include_archived:
        query = query.where(Run.status != ARCHIVED_RUN_STATUS)
    query = _search(query, search, (Run.name,)).order_by(Run.name, Run.id)
    page, rows = _page(db, query, Run.id, selection, {"study": study.model_dump(mode="json")})
    return _finish(
        ResponseInputRunPage(
            study=study,
            runs=[ResponseInputRun.model_validate(row) for row in rows],
            **page,
        )
    )


def _envelope(context: ResponseInputContext) -> dict[str, JsonValue]:
    return {"context": context.model_dump(mode="json")}


def _acquisitions(
    workspace_id: UUID,
    run_id: UUID,
    source_kind: str | None,
    search: str | None,
) -> Select[UUID, UUID, str, str, JsonValue, str | None, str | None, str | None]:
    native = Acquisition.native_origin
    common = ("schema_version", native["schema_version"], "kind", native["kind"])
    origin = case(
        (
            native["kind"].astext == "source_relative",
            func.jsonb_build_object(*common, "data_source_id", native["data_source_id"]),
        ),
        (
            native["kind"].astext == "manual_entry",
            func.jsonb_strip_nulls(
                func.jsonb_build_object(
                    *common, "entry_id", native["entry_id"], "assay_set", native["assay_set"]
                )
            ),
        ),
        else_=func.jsonb_build_object(*common),
    )
    query = select(
        Acquisition.id,
        Acquisition.run_id,
        Acquisition.source_kind,
        Acquisition.identity_status,
        origin.label("native_origin"),
        Acquisition.instrument_label,
        Acquisition.channel_label,
        Acquisition.technical_replicate_label,
    ).where(Acquisition.workspace_id == workspace_id, Acquisition.run_id == run_id)
    segments = (
        select(AcquisitionSourceSegment.id)
        .join(DataSource, DataSource.id == AcquisitionSourceSegment.data_source_id)
        .where(AcquisitionSourceSegment.acquisition_id == Acquisition.id)
    )
    query = query.where(
        or_(~segments.exists(), segments.where(DataSource.removed_at.is_(None)).exists())
    )
    if source_kind is not None:
        query = query.where(Acquisition.source_kind == source_kind)
    return _search(
        query,
        search,
        (
            Acquisition.instrument_label,
            Acquisition.channel_label,
            Acquisition.technical_replicate_label,
        ),
    ).order_by(Acquisition.id)


def list_input_acquisitions(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    run_id: UUID,
    selection: DiscoverySelection,
    *,
    as_reference: bool = False,
    source_kind: str | None = None,
    search: str | None = None,
) -> ResponseAcquisitionPage:
    """List recorded streams by source kind without inferring metric or quality eligibility."""
    context = _context(db, workspace_id, experiment_id, run_id, as_reference)
    query = _acquisitions(workspace_id, run_id, source_kind, search)
    page, rows = _page(db, query, Acquisition.id, selection, _envelope(context))
    return _finish(
        ResponseAcquisitionPage(
            context=context,
            acquisitions=[ResponseAcquisition.model_validate(row) for row in rows],
            **page,
        )
    )


def list_run_acquisitions(
    db: Session,
    workspace_id: UUID,
    run_id: UUID,
    selection: DiscoverySelection,
    *,
    source_kind: str | None = None,
    search: str | None = None,
) -> RunAcquisitionPage:
    """List one run's recorded streams without a study context."""
    visible = db.scalar(select(Run.id).where(Run.workspace_id == workspace_id, Run.id == run_id))
    if visible is None:
        raise NotVisible()
    query = _acquisitions(workspace_id, run_id, source_kind, search)
    page, rows = _page(db, query, Acquisition.id, selection, {"run_id": str(run_id)})
    return _finish(
        RunAcquisitionPage(
            run_id=run_id,
            acquisitions=[ResponseAcquisition.model_validate(row) for row in rows],
            **page,
        )
    )


def list_input_events(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    run_id: UUID,
    selection: DiscoverySelection,
    *,
    as_reference: bool = False,
    event_type: str | None = None,
) -> ResponseEventPage:
    """List recorded event timestamps and untimed identities without loading descriptions."""
    context = _context(db, workspace_id, experiment_id, run_id, as_reference)
    query = select(
        RunEvent.id,
        RunEvent.event_type,
        RunEvent.event_kind,
        RunEvent.event_ts_utc,
        RunEvent.time_source,
    ).where(RunEvent.run_id == run_id)
    if event_type is not None:
        query = query.where(event_type_matches(RunEvent.event_type, event_type))
    query = query.order_by(RunEvent.event_ts_utc.asc().nullslast(), *event_order())
    page, rows = _page(db, query, RunEvent.id, selection, _envelope(context))
    return _finish(
        ResponseEventPage(
            context=context,
            events=[ResponseEvent.model_validate(row) for row in rows],
            **page,
        )
    )


def list_input_phases(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    run_id: UUID,
    selection: DiscoverySelection,
    *,
    as_reference: bool = False,
    phase_type: str | None = None,
) -> ResponsePhasePage:
    """List recorded phase bounds without resolving events or filling absent coordinates."""
    context = _context(db, workspace_id, experiment_id, run_id, as_reference)
    query = select(
        ProcessPhase.id,
        ProcessPhase.phase_type,
        ProcessPhase.start_event_id,
        ProcessPhase.end_event_id,
        ProcessPhase.start_ts_utc,
        ProcessPhase.end_ts_utc,
        ProcessPhase.start_time_hours,
        ProcessPhase.end_time_hours,
    ).where(ProcessPhase.run_id == run_id)
    if phase_type is not None:
        query = query.where(ProcessPhase.phase_type == phase_type)
    query = query.order_by(ProcessPhase.id)
    page, rows = _page(db, query, ProcessPhase.id, selection, _envelope(context))
    return _finish(
        ResponsePhasePage(
            context=context,
            phases=[ResponsePhase.model_validate(row) for row in rows],
            **page,
        )
    )


def selected_metrics(db: Session, ids: list[UUID]) -> SelectedMetricsRead:
    """Resolve every selected UUID regardless of activity/review browse filters."""
    if not 1 <= len(ids) <= 12 or len(set(ids)) != len(ids):
        raise Refusal(RefusalKind.INVALID, "invalid_metric_selection", headers=NO_STORE)
    epoch = str(read_catalog_epoch(db))
    query = select(
        MeasurementType.id,
        MeasurementType.code,
        MeasurementType.name.label("display_name"),
        MeasurementType.measurement_category,
        MeasurementType.quantity_kind,
        MeasurementType.species,
        MeasurementType.default_unit_id,
        MeasurementType.method,
        MeasurementType.basis,
        MeasurementType.wavelength,
        MeasurementType.assay_type,
        MeasurementType.is_timeseries,
        MeasurementType.is_active,
        MeasurementType.is_reviewed,
        MeasurementType.updated_at,
    ).where(MeasurementType.id.in_(ids))
    overhead = len(json.dumps({"metrics": [], "catalogue_epoch": epoch}).encode())
    rows = _bounded_records(
        db, query, overhead=overhead, expected_count=len(ids), missing_code="metric_not_found"
    )
    by_id = {row["id"]: SelectedMetric.model_validate(row) for row in rows}
    active = active_plan(db)
    if active is not None and changed_plan_rows(db, active.registration, int(epoch)) is None:
        plan = registered_plan(active.registration)
        if plan.rate_units is not None and len(plan.rate_units) > 0:
            actual = {row.output_unit_id: row.numerator_unit_id for row in load_rate_units(db)}
            pins = {
                pin.output_unit_id: pin
                for pin in plan.rate_units
                if pin.output_unit_id in actual
                and actual[pin.output_unit_id] == pin.numerator_unit_id
            }
            for approval in plan.metrics:
                if (
                    approval.metric_id in by_id
                    and approval.rate_approvals is not None
                    and len(approval.rate_approvals) > 0
                ):
                    choices = [
                        ResponseRateChoice(approval=rate, relation=pins[rate.output_unit_id])
                        for rate in approval.rate_approvals
                        if rate.output_unit_id in pins
                    ]
                    by_id[approval.metric_id] = by_id[approval.metric_id].model_copy(
                        update={"rate_choices": choices}
                    )
    return _finish(
        SelectedMetricsRead(metrics=[by_id[identity] for identity in ids], catalogue_epoch=epoch)
    )
