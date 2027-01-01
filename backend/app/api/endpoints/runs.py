"""Endpoints for run-centric data access."""

import json
import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import (
    union_all,
)
from sqlalchemy.engine import Row
from sqlalchemy.orm import Session

from app.api.admission import demo_preparation, get_scientific_db
from app.api.command_routes import run_command
from app.api.endpoints.samples import HOURS_DISAGREE
from app.api.refusals import (
    TEXT,
    coded_refusal,
    coded_validation_responses,
    refusal_responses,
    validation_responses,
)
from app.api.run_discovery import run_discovery_filters
from app.auth import (
    active_workspace,
    optional_idempotency_key,
    parse_id_or_not_found,
    require_idempotency_key,
    require_workspace_admin,
    require_workspace_scientist,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.digests import sha256_hex
from app.core.elapsed import INVALID_RUN_FILTER, validate_hour_window
from app.core.listing import Offset
from app.core.metric_filter import normalize_metric_filter
from app.core.performance import performance_phase
from app.core.quality import (
    DEFAULT_QUALITY_FILTER,
    requested_quality_filter,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.core.release import running_release
from app.db.database import (
    get_db,
)
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    Organism,
    ProcessPhase,
    Run,
    RunEvent,
)
from app.models.run_events import event_order
from app.schemas.audit import ChangeReasonPayload
from app.schemas.auth import Principal
from app.schemas.common import DIGEST_PATTERN
from app.schemas.data_revision import parse_data_revision_wire
from app.schemas.run_series import LiveSeriesRepresentation, RunAssayPlotGroup, RunDataVariable
from app.schemas.run_summaries import MAX_SUMMARY_RUNS, RunSummaryResponse
from app.schemas.runs import (
    RUN_DETAIL_REPRESENTATION,
    ClassifiedRunEventRead,
    ComparisonMetricList,
    ComparisonMetricSelection,
    ProcessPhaseCreate,
    ProcessPhaseListResponse,
    ProcessPhaseUpdate,
    RunCommandReceiptRead,
    RunComparisonRequest,
    RunComparisonResponse,
    RunDataResponse,
    RunDataWarning,
    RunDetail,
    RunEventCreate,
    RunEventsResponse,
    RunFacetBucket,
    RunFacetField,
    RunFacets,
    RunFacetsResponse,
    RunListItem,
    RunListResponse,
    RunSortField,
    RunSortOrder,
    RunUpdate,
)
from app.services.command_receipts import command_body
from app.services.comparison_metrics import comparison_metrics
from app.services.phase_intervals import INVALID_PROCESS_PHASE
from app.services.run_commands import (
    archive_run as archive_run_command,
)
from app.services.run_commands import (
    create_run_event as create_run_event_command,
)
from app.services.run_commands import (
    create_run_phase as create_run_phase_command,
)
from app.services.run_commands import (
    update_run as update_run_command,
)
from app.services.run_commands import (
    update_run_phase as update_run_phase_command,
)
from app.services.run_commands import visible_run
from app.services.run_companions import (
    process_phase_read,
    read_run_companions,
    run_event_summary,
)
from app.services.run_comparison import build_run_comparison
from app.services.run_data_warnings import run_data_warnings
from app.services.run_detail import replacement_pending, run_detail_read
from app.services.run_discovery import (
    DEFAULT_RUN_SORT,
    DEFAULT_RUN_SORT_ORDER,
    DISCOVERY_FACET_FIELDS,
    RunDiscoveryFilters,
    apply_run_discovery_filters,
    facet_statements,
    facet_value,
    run_sort_criteria,
    run_summary_query,
)
from app.services.run_export_sources import delegated_allowed_run_ids
from app.services.run_series_wire import (
    pack_run_assay_groups,
    pack_run_data_variable,
)
from app.services.run_summaries import (
    parse_summary_columns,
    summarize_runs,
    summary_request_refusal,
)
from app.services.scientific_catalog import (
    read_catalog_epoch,
    run_data_catalog_fingerprint,
    scientific_catalog_fingerprint,
    scientific_metric_definitions,
)
from app.services.series_queries import (
    SeriesScope,
    SeriesSelection,
    prepare_series,
)

logger = logging.getLogger(__name__)
router = APIRouter()
RUN_DATA_PRIVATE_VARY = "Authorization, Cookie, X-Workspace-ID"
RUN_DATA_IMMUTABLE_CACHE_CONTROL = "private, max-age=31536000, immutable"
RUN_DETAIL_CACHE_CONTROL = "private, no-cache"
_FILTER_REFUSED = coded_validation_responses(INVALID_RUN_FILTER, message=TEXT)
_PHASE_REFUSED = validation_responses(
    coded_refusal(INVALID_PROCESS_PHASE, message=TEXT), HOURS_DISAGREE
)


def _run_list_item_from_row[*Columns](row: Row[*Columns]) -> RunListItem:
    return RunListItem.model_validate(
        {
            **row._mapping,
            "id": str(row.id),
            "experiment_id": str(row.experiment_id) if row.experiment_id else None,
        }
    )


def _get_scoped_run_or_404(
    db: Session,
    run_id: str | UUID,
    actor: Principal,
    *,
    for_update: bool = False,
) -> Run:
    """Load a run only within the active workspace.

    Mutation paths pass ``for_update`` to hold a row lock: a flush writes only the touched
    attributes, so a concurrent write would make the audit row's ``after`` describe a
    state the run was never in.
    """
    scoped_id = parse_id_or_not_found(run_id)
    query = scope_workspace_query(db.query(Run), Run.workspace_id, actor).filter(
        Run.id == scoped_id
    )
    if for_update:
        query = query.with_for_update()
    run = query.first()
    if run is None:
        raise workspace_not_found()
    return run


@router.get(
    "/runs",
    response_model=RunListResponse,
    responses=_FILTER_REFUSED,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_runs(
    request: Request,
    filters: RunDiscoveryFilters = Depends(run_discovery_filters),
    sort: RunSortField = DEFAULT_RUN_SORT,
    order: RunSortOrder = DEFAULT_RUN_SORT_ORDER,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunListResponse:
    """List workspace runs with server-side discovery filters, ordering and pagination."""
    with performance_phase("db_fetch") as phase:
        total_query = apply_run_discovery_filters(
            scope_workspace_query(db.query(Run), Run.workspace_id, actor),
            filters,
            delegated_allowed_run_ids(actor),
            search_notes=actor.delegated is None,
        )
        total = total_query.count()
        summary_query = apply_run_discovery_filters(
            scope_workspace_query(
                run_summary_query(db),
                Run.workspace_id,
                actor,
            ),
            filters,
            delegated_allowed_run_ids(actor),
            search_notes=actor.delegated is None,
        )
        rows = (
            summary_query.order_by(*run_sort_criteria(sort, order))
            .offset(offset)
            .limit(limit)
            .all()
        )
        phase.annotate(row_count=len(rows))

    with performance_phase("python_transform") as phase:
        summaries = [_run_list_item_from_row(row) for row in rows]
        phase.annotate(output_run_count=len(summaries))

    with performance_phase("response_model_validation"):
        return RunListResponse(
            runs=summaries,
            total=total,
            limit=limit,
            offset=offset,
        )


@router.get(
    "/runs/facets",
    response_model=RunFacetsResponse,
    responses=_FILTER_REFUSED,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_facets(
    request: Request,
    filters: RunDiscoveryFilters = Depends(run_discovery_filters),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunFacetsResponse:
    """Return all strains, media and seed sources and up to 50 values per other facet."""
    filtered_query = apply_run_discovery_filters(
        scope_workspace_query(
            db.query(
                Run.id.label("id"),
                Run.run_metadata.label("metadata"),
                Run.operation_mode,
                Run.strain,
                Organism.scientific_name.label("organism"),
            ).outerjoin(Organism, Organism.code == Run.organism_code),
            Run.workspace_id,
            actor,
        ),
        filters,
    )
    filtered_runs = filtered_query.cte("filtered_runs")
    rows = db.execute(union_all(*facet_statements(filtered_runs))).all()
    buckets: dict[str, list[RunFacetBucket]] = {field: [] for field in DISCOVERY_FACET_FIELDS}
    missing_counts = {field: 0 for field in DISCOVERY_FACET_FIELDS}
    for field, value, count, missing in rows:
        if missing:
            missing_counts[field] = count
            continue
        if field == "seed_source":
            key, name, bank, lot = json.loads(value)
            label = (
                f"{name} · {key[:8]}"
                if name is not None
                else f"{bank} · lot {lot if lot is not None else 'not recorded'}"
            )
            buckets[field].append(RunFacetBucket(value=key, label=label, count=count))
        else:
            buckets[field].append(RunFacetBucket(value=facet_value(field, value), count=count))
    for field in DISCOVERY_FACET_FIELDS:
        if field == "seed_source":
            buckets[field].sort(key=lambda bucket: (str(bucket.label).casefold(), bucket.value))
            continue
        buckets[field].sort(key=lambda bucket: (-bucket.count, bucket.value))
        if field not in {"strain", "medium"}:
            buckets[field] = buckets[field][:50]

    total = filtered_query.count()
    return RunFacetsResponse(
        total=total,
        facets=RunFacets(
            **{
                field: RunFacetField(
                    buckets=buckets[field],
                    missing_count=missing_counts[field],
                )
                for field in DISCOVERY_FACET_FIELDS
            }
        ),
    )


@router.get(
    "/runs/summary",
    response_model=RunSummaryResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_summaries(
    request: Request,
    ids: list[UUID] = Query(..., description="Run ids on the current page."),
    columns: list[str] | None = Query(
        None, description="Metric columns as metric:<code>:last|mean|min|max."
    ),
    sparkline: str | None = Query(
        None,
        description="Comma-separated headline-metric candidates, best first.",
    ),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> RunSummaryResponse:
    """Summarise one page of runs: quality counts, a headline trend and metric columns.

    Runs the caller cannot see are omitted, not reported: a hidden run and a missing run
    must be indistinguishable, and a per-run 404 inside a batch would distinguish them.
    """
    if len(ids) > MAX_SUMMARY_RUNS:
        raise summary_request_refusal(f"at most {MAX_SUMMARY_RUNS} run ids per request")
    requested = parse_summary_columns(columns)
    candidates = [code.strip() for code in (sparkline or "").split(",") if code.strip()]

    visible = [
        row.id
        for row in scope_workspace_query(db.query(Run.id), Run.workspace_id, actor)
        .filter(Run.id.in_(ids))
        .order_by(Run.id)
        .all()
    ]
    if not visible:
        return RunSummaryResponse()

    return summarize_runs(db, actor, visible, requested, candidates)


@router.post(
    "/runs/compare/metrics",
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
)
@limiter.limit(DATA_LIMIT)
def list_comparison_metrics(
    request: Request,
    selection: ComparisonMetricSelection,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ComparisonMetricList:
    """List metrics available for an elapsed-time comparison at default quality."""
    return comparison_metrics(db, actor, list(dict.fromkeys(map(str, selection.run_ids))))


@router.post(
    "/runs/compare",
    response_model=RunComparisonResponse,
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
)
@limiter.limit(DATA_LIMIT)
def compare_runs(
    request: Request,
    comparison: RunComparisonRequest,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> RunComparisonResponse:
    """Compare sparse channel and assay observations across runs."""
    return build_run_comparison(
        db, actor, comparison, missing_code="comparison_runs_not_found"
    ).response


@router.get(
    "/runs/{run_id}",
    response_model=RunDetail,
    responses=refusal_responses(
        503,
        "The run detail read exceeded its budget",
        coded_refusal("scientific_read_unavailable"),
    ),
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run(
    request: Request,
    run_id: str,
    response: Response,
    if_none_match: Annotated[str | None, Header()] = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> RunDetail | Response:
    """Get detailed information about a specific run."""
    run = _get_scoped_run_or_404(db, run_id, actor)

    catalog_fingerprint = run_data_catalog_fingerprint(db)
    organism_stamp = "" if run.organism is None else run.organism.updated_at.isoformat()
    citation = active_workspace(actor).dataset_citation
    citation_stamp = "" if citation is None else citation.model_dump_json()
    pending = replacement_pending(db, run)
    identity = (
        f"{RUN_DETAIL_REPRESENTATION}:{run.id}:{run.data_revision}:"
        f"{run.updated_at.isoformat()}:{catalog_fingerprint}:{running_release()}:"
        f"{organism_stamp}:{citation_stamp}:{pending}"
    ).encode()
    etag = f'"{sha256_hex(identity)}"'
    cache_headers = {
        "Cache-Control": RUN_DETAIL_CACHE_CONTROL,
        "Vary": RUN_DATA_PRIVATE_VARY,
        "ETag": etag,
    }
    if if_none_match == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=cache_headers)
    for name, value in cache_headers.items():
        response.headers[name] = value

    return run_detail_read(db, actor, run, catalog_fingerprint=catalog_fingerprint).model_copy(
        update={"replacing_file": pending}
    )


@router.patch(
    "/runs/{run_id}",
    response_model=RunCommandReceiptRead,
    responses={
        **refusal_responses(
            409,
            "The status move is not one a command may make, or the key was reused",
            coded_refusal("run_status_move_refused", **{"from": TEXT, "to": TEXT}),
            coded_refusal("idempotency_key_mismatch"),
        ),
        **validation_responses(
            coded_refusal("organism_unknown", message=TEXT, organism_code=TEXT),
            coded_refusal("organism_inactive", message=TEXT, organism_code=TEXT),
            coded_refusal("run_strain_without_organism", message=TEXT),
        ),
    },
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def update_run(
    request: Request,
    response: Response,
    run_id: str,
    run_update: RunUpdate,
    key: str | None = Depends(optional_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Edit run details, declare the absolute origin of elapsed time, or set the organism.

    Archiving stays on the admin-gated DELETE, so no status here can archive.
    """
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.update",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(run_update, partial=True),
        change_reason=run_update.change_reason,
        change_reason_note=run_update.change_reason_note,
        handler=lambda context, scoped_id: update_run_command(db, context, scoped_id, run_update),
    )


@router.delete(
    "/runs/{run_id}",
    response_model=RunCommandReceiptRead,
    dependencies=[Depends(require_workspace_admin)],
)
@limiter.limit(WRITE_LIMIT)
def archive_run(
    request: Request,
    response: Response,
    run_id: str,
    change_reason: Annotated[ChangeReasonPayload, Query()],
    reason: str | None = Query(
        None,
        max_length=500,
        description="Why the run is being archived. Recorded in the audit trail.",
    ),
    key: str | None = Depends(optional_idempotency_key),
    actor: Principal = Depends(require_workspace_admin),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Archive a run. Nothing is hard-deleted, so the run stays restorable."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.archive",
        target=("run_id", run_id),
        minimum_role="admin",
        visible=visible_run,
        body={
            "reason": reason,
            "change_reason": change_reason.change_reason.value,
            "change_reason_note": change_reason.change_reason_note,
        },
        change_reason=change_reason.change_reason,
        change_reason_note=change_reason.change_reason_note,
        handler=lambda context, scoped_id: archive_run_command(db, context, scoped_id, reason),
    )


@router.get(
    "/runs/{run_id}/data",
    response_model=RunDataResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_data(
    request: Request,
    run_id: str,
    response: Response,
    series_representation: Annotated[LiveSeriesRepresentation, Query()],
    max_points: int = Query(1000, ge=10, le=10000),
    quality: str | None = Query(None, description="Comma-separated quality values."),
    metrics: Annotated[
        list[str] | None,
        Query(description="Repeat for each exact public metric identifier."),
    ] = None,
    start_hours: Annotated[float | None, Query()] = None,
    end_hours: Annotated[float | None, Query()] = None,
    catalog: Annotated[str | None, Query(pattern=DIGEST_PATTERN)] = None,
    rev: Annotated[
        str | None,
        Query(description="Exact canonical run data revision expected by this read."),
    ] = None,
    release: Annotated[
        str | None,
        Query(description="The server release the run detail record reported."),
    ] = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> RunDataResponse:
    """Get time-series data for a run."""
    with performance_phase("db_fetch"):
        run = _get_scoped_run_or_404(db, run_id, actor)
        catalog_rows_fingerprint = scientific_catalog_fingerprint(db)
        catalog_fingerprint = run_data_catalog_fingerprint(
            db, catalog_rows_fingerprint=catalog_rows_fingerprint
        )
    if (catalog is not None and catalog != catalog_fingerprint) or (
        release is not None and release != running_release()
    ):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "run_data_revision_mismatch",
                "current_data_revision": str(run.data_revision),
                "current_catalog_fingerprint": catalog_fingerprint,
            },
            headers={**NO_STORE, "Vary": RUN_DATA_PRIVATE_VARY},
        )

    if rev is not None:
        try:
            requested_revision = parse_data_revision_wire(rev)
        except ValueError as exc:
            raise Refusal(
                RefusalKind.INVALID,
                "invalid_data_revision",
                message=str(exc),
                headers={
                    **NO_STORE,
                    "Vary": RUN_DATA_PRIVATE_VARY,
                },
            ) from exc
        if requested_revision != run.data_revision:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "run_data_revision_mismatch",
                    "current_data_revision": str(run.data_revision),
                    "current_catalog_fingerprint": catalog_fingerprint,
                },
                headers={
                    **NO_STORE,
                    "Vary": RUN_DATA_PRIVATE_VARY,
                },
            )

    response.headers["Cache-Control"] = (
        RUN_DATA_IMMUTABLE_CACHE_CONTROL
        if rev is not None and catalog is not None and release is not None
        else NO_STORE["Cache-Control"]
    )
    response.headers["Vary"] = RUN_DATA_PRIVATE_VARY

    allowed_qualities = requested_quality_filter(quality) or DEFAULT_QUALITY_FILTER

    selected_metrics = normalize_metric_filter(metrics) if metrics is not None else None

    validate_hour_window(start_hours, end_hours)

    with performance_phase("db_fetch") as phase:
        prepared = prepare_series(
            db,
            actor,
            SeriesScope(
                runs=(run,),
                catalog_fingerprint=catalog_fingerprint,
                catalog_rows_fingerprint=catalog_rows_fingerprint,
                catalogue_epoch=read_catalog_epoch(db),
            ),
            SeriesSelection(
                run_ids=(str(run.id),),
                qualities=allowed_qualities,
                point_budget=max_points,
                metric_codes=tuple(selected_metrics) if selected_metrics is not None else None,
                start_hours=start_hours,
                end_hours=end_hours,
            ),
            include_reported=True,
        )
        phase.annotate(row_count=prepared.hydrated_measurement_count)
        warnings = run_data_warnings(db, actor, run_id)
        companions, assay_rows, censored_rows, reported_rows = read_run_companions(
            db,
            run.id,
            run=run,
            catalog_fingerprint=catalog_rows_fingerprint,
            metric_codes=selected_metrics,
            qualities=allowed_qualities,
            start_hours=start_hours,
            end_hours=end_hours,
        )
        metric_definitions = scientific_metric_definitions(db)

    transformation = performance_phase("python_transform")
    variables = [
        pack_run_data_variable(item) for item in prepared.series if item.display_only_reason is None
    ]
    assay_groups = pack_run_assay_groups(assay_rows)
    censored_groups = pack_run_assay_groups(censored_rows)

    units_by_metric: dict[str, set[str | None]] = {}
    for variable in prepared.series:
        if variable.display_only_reason is not None:
            continue
        units_by_metric.setdefault(variable.variable_name, set()).add(variable.unit)
    mixed = {metric: units for metric, units in units_by_metric.items() if len(units) > 1}
    if mixed:
        warnings.append(
            RunDataWarning(
                code="unit_mismatch",
                message=(
                    "Different stored units are returned as separate series; "
                    "values are not converted."
                ),
                count=sum(
                    variable.original_point_count
                    for variable in prepared.series
                    if variable.variable_name in mixed
                ),
                detail=[
                    {
                        "metric": metric,
                        "units": sorted(units, key=lambda unit: (unit is not None, unit or "")),
                    }
                    for metric, units in sorted(mixed.items())
                ],
            )
        )

    # The union of per-variable grids, so it can exceed max_points by design.
    unified_time = sorted({time_hours for item in prepared.series for time_hours in item.times})

    downsampled = any(item.excluded_point_count > 0 for item in prepared.series)
    transformation.annotate(
        input_row_count=prepared.hydrated_measurement_count,
        output_series_count=len(variables),
        output_point_count=prepared.retained_point_count,
    )
    transformation.finish()

    with performance_phase("response_model_validation"):
        return RunDataResponse(
            series_representation=series_representation,
            run_id=str(run.id),
            catalog_fingerprint=catalog_fingerprint,
            **companions,
            assay_results=[RunAssayPlotGroup.model_validate(group) for group in assay_groups],
            assay_censored_results=[
                RunAssayPlotGroup.model_validate(group) for group in censored_groups
            ],
            metric_definitions=metric_definitions,
            data_revision=run.data_revision,
            origin_ts_utc=run.origin_ts_utc,
            origin_kind=run.origin_kind,
            unified_time=unified_time,
            reported_variables=[
                RunDataVariable.model_validate(pack_run_data_variable(item))
                for item in prepared.series
                if item.display_only_reason is not None
            ],
            reported_assays=[
                RunAssayPlotGroup.model_validate(group)
                for group in pack_run_assay_groups(reported_rows)
            ],
            variables=[RunDataVariable.model_validate(variable) for variable in variables],
            quality_filter=list(allowed_qualities),
            quality_exclusions=list(prepared.quality_exclusions),
            eligibility_exclusions=list(prepared.eligibility_exclusions),
            downsampled=downsampled,
            downsample_method="minmax" if downsampled else None,
            warnings=warnings,
        )


@router.get(
    "/runs/{run_id}/events",
    response_model=RunEventsResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_events(
    request: Request,
    run_id: str,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunEventsResponse:
    """Get all events for a run."""
    run = _get_scoped_run_or_404(db, run_id, actor)

    events = (
        db.query(RunEvent)
        .filter(RunEvent.run_id == run_id)
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), *event_order())
        .all()
    )

    return RunEventsResponse(
        run_id=str(run.id),
        events=[
            ClassifiedRunEventRead(
                **run_event_summary(event).model_dump(),
                event_kind=event.event_kind,
                source=event.import_source,
                kind_origin=event.kind_origin,
                trigger=event.trigger,
            )
            for event in events
        ],
        total=len(events),
    )


@router.post(
    "/runs/{run_id}/events",
    response_model=RunCommandReceiptRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def create_run_event(
    request: Request,
    response: Response,
    run_id: str,
    event: RunEventCreate,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Create a new event for a run (requires authentication)."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.event.create",
        target=("run_id", run_id),
        minimum_role="technician",
        visible=visible_run,
        body=command_body(event),
        handler=lambda context, scoped_id: create_run_event_command(db, context, scoped_id, event),
    )


@router.get(
    "/runs/{run_id}/phases",
    response_model=ProcessPhaseListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_phases(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ProcessPhaseListResponse:
    """List process phases for a run."""
    run = _get_scoped_run_or_404(db, run_id, actor)
    phases = (
        db.query(ProcessPhase)
        .filter(ProcessPhase.run_id == run.id)
        .order_by(
            ProcessPhase.start_time_hours.asc().nullsfirst(),
            ProcessPhase.start_ts_utc.asc().nullsfirst(),
            ProcessPhase.created_at.asc(),
        )
        .all()
    )
    return ProcessPhaseListResponse(
        run_id=str(run.id),
        phases=[process_phase_read(phase) for phase in phases],
        total=len(phases),
    )


@router.post(
    "/runs/{run_id}/phases",
    response_model=RunCommandReceiptRead,
    status_code=status.HTTP_201_CREATED,
    responses=_PHASE_REFUSED,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def create_run_phase(
    request: Request,
    response: Response,
    run_id: UUID,
    phase: ProcessPhaseCreate,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Create a process phase for a run."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.phase.create",
        target=("run_id", run_id),
        minimum_role="technician",
        visible=visible_run,
        body=command_body(phase),
        handler=lambda context, scoped_id: create_run_phase_command(db, context, scoped_id, phase),
    )


@router.put(
    "/runs/{run_id}/phases/{phase_id}",
    response_model=RunCommandReceiptRead,
    responses=_PHASE_REFUSED,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def update_run_phase(
    request: Request,
    response: Response,
    run_id: UUID,
    phase_id: UUID,
    phase_update: ProcessPhaseUpdate,
    key: str | None = Depends(optional_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Update a process phase for a run."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.phase.update",
        target=("run_id", run_id),
        minimum_role="technician",
        visible=visible_run,
        path={"phase_id": str(phase_id)},
        body=command_body(phase_update, partial=True),
        change_reason=phase_update.change_reason,
        change_reason_note=phase_update.change_reason_note,
        handler=lambda context, scoped_id: update_run_phase_command(
            db, context, scoped_id, phase_id, phase_update
        ),
    )
