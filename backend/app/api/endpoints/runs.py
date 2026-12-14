"""Endpoints for run-centric data access."""

import logging
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import MISSING
from sqlalchemy import (
    union_all,
)
from sqlalchemy.engine import Row
from sqlalchemy.orm import Session
from starlette.types import Receive, Scope, Send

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
from app.core.digests import ASCII_COMPACT, canonical_digest, sha256_hex
from app.core.elapsed import INVALID_RUN_FILTER, validate_hour_window
from app.core.listing import Offset
from app.core.metric_filter import normalize_metric_filter
from app.core.performance import performance_phase
from app.core.quality import (
    DEFAULT_QUALITY_FILTER,
    normalize_quality_filter,
    requested_quality_filter,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.core.release import running_release
from app.core.run_status import RunStatusValue
from app.db.database import (
    ScientificReadUnavailable,
    get_db,
    scientific_read_session,
)
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    Organism,
    ProcessPhase,
    Run,
    RunEvent,
)
from app.schemas.auth import Principal
from app.schemas.common import DIGEST_PATTERN
from app.schemas.data_revision import parse_data_revision_wire
from app.schemas.run_series import LiveSeriesRepresentation, RunComparisonSeries, RunDataVariable
from app.schemas.run_summaries import MAX_SUMMARY_RUNS, RunSummaryResponse
from app.schemas.runs import (
    MAX_SEED,
    MIN_SEED,
    RUN_DETAIL_REPRESENTATION,
    ClassifiedRunEventRead,
    ProcessPhaseCreate,
    ProcessPhaseListResponse,
    ProcessPhaseUpdate,
    RunAssayPlotGroup,
    RunCommandReceiptRead,
    RunComparisonAlignment,
    RunComparisonMetric,
    RunComparisonMissingSeries,
    RunComparisonRequest,
    RunComparisonResponse,
    RunComparisonWarning,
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
    RunSummary,
    RunUpdate,
)
from app.services.audit_snapshots import (
    AnalysisWarningCode,
)
from app.services.command_receipts import command_body
from app.services.comparison_assays import with_comparison_assays
from app.services.comparison_at_time import ComparisonAtTimes
from app.services.comparison_collectors import ComparisonCollectors
from app.services.comparison_treatments import compare_treatments
from app.services.event_anchors import comparison_anchor_origins
from app.services.run_commands import (
    INVALID_PROCESS_PHASE,
    visible_run,
)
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
from app.services.run_companions import (
    kinded_run_event_summary,
    process_phase_read,
    read_cohort_events,
    read_run_companions,
    run_event_summary,
)
from app.services.run_data_warnings import run_data_warnings
from app.services.run_detail import run_detail_read
from app.services.run_discovery import (
    DEFAULT_RUN_SORT,
    DEFAULT_RUN_SORT_ORDER,
    DISCOVERY_FACET_FIELDS,
    DISCOVERY_STRING_FIELDS,
    MAX_DOUBLE_PRECISION,
    RunDiscoveryFilters,
    apply_run_discovery_filters,
    facet_statements,
    facet_value,
    run_sort_criteria,
    run_summary_query,
)
from app.services.run_export import (
    BUNDLE_COMPONENTS,
    DEFAULT_COMPONENTS,
    BundleTooLarge,
    SourceChecksumMismatch,
    bundle_filename,
    parse_bundle_components,
    prepare_run_bundle,
)
from app.services.run_series_wire import (
    pack_comparison_assay_series,
    pack_comparison_series,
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
from app.services.series_diagnostics import no_curated_measurement_diagnostics
from app.services.series_queries import (
    SeriesScope,
    SeriesSelection,
    comparison_source_names,
    prepare_series,
    resolve_series_scope,
)
from app.services.treatment_summaries import treatment_time_results

logger = logging.getLogger(__name__)
router = APIRouter()
RUN_DATA_PRIVATE_VARY = "Authorization, Cookie, X-Workspace-ID"
RUN_DATA_IMMUTABLE_CACHE_CONTROL = "private, max-age=31536000, immutable"
RUN_DETAIL_CACHE_CONTROL = "private, no-cache"
_FILTER_REFUSED = coded_validation_responses(INVALID_RUN_FILTER, message=TEXT)
_PHASE_REFUSED = validation_responses(
    coded_refusal(INVALID_PROCESS_PHASE, message=TEXT), HOURS_DISAGREE
)
STRICT_COMPATIBILITY_WARNING_CODES = {
    AnalysisWarningCode.UNIT_MISMATCH.value,
    AnalysisWarningCode.BASIS_MISMATCH.value,
    AnalysisWarningCode.METHOD_MISMATCH.value,
    AnalysisWarningCode.MISSING_ANCHOR.value,
    AnalysisWarningCode.MISSING_PHASE.value,
    AnalysisWarningCode.MISSING_ABSOLUTE_TIMESTAMPS.value,
    AnalysisWarningCode.MISSING_RELATIVE_TIME.value,
    AnalysisWarningCode.UNSAFE_CONVERSION.value,
}


def _run_list_item_from_row[*Columns](row: Row[*Columns]) -> RunListItem:
    return RunListItem(
        id=str(row.id),
        name=row.name,
        status=cast(RunStatusValue, row.status),
        data_revision=row.data_revision,
        timezone=row.timezone,
        origin_ts_utc=row.origin_ts_utc,
        origin_kind=row.origin_kind,
        run_start_ts_utc=row.run_start_ts_utc,
        run_end_ts_utc=row.run_end_ts_utc,
        created_at=row.created_at,
        experiment_id=str(row.experiment_id) if row.experiment_id else None,
        experiment_name=row.experiment_name,
        program=row.program,
        site=row.site,
        scale_l=row.scale_l,
        organism=row.organism,
        product=row.product,
        model_key=row.model_key,
        operation_mode=row.operation_mode,
        campaign=row.campaign,
        seed=row.seed,
        tags=row.tags,
        duration_hours=row.duration_hours,
    )


def _run_summary_from_model(run: Run) -> RunSummary:
    metadata = run.run_metadata or {}
    tags = metadata.get("tags")
    return RunSummary(
        id=str(run.id),
        name=run.name,
        status=run.status,
        data_revision=run.data_revision,
        timezone=run.timezone,
        origin_ts_utc=run.origin_ts_utc,
        origin_kind=run.origin_kind,
        run_start_ts_utc=run.run_start_ts_utc,
        run_end_ts_utc=run.run_end_ts_utc,
        created_at=run.created_at,
        experiment_id=str(run.experiment_id) if run.experiment_id else None,
        **{
            field: value
            if isinstance((value := metadata.get(field)), str) and len(value) > 0
            else None
            for field in DISCOVERY_STRING_FIELDS
        },
        operation_mode=run.operation_mode,
        organism=None if run.organism is None else run.organism.scientific_name,
        scale_l=(
            value
            if isinstance((value := metadata.get("scale_l")), int | float)
            and not isinstance(value, bool)
            and -float(MAX_DOUBLE_PRECISION) <= value <= float(MAX_DOUBLE_PRECISION)
            else None
        ),
        seed=(
            value
            if isinstance((value := metadata.get("seed")), int)
            and not isinstance(value, bool)
            and MIN_SEED <= value <= MAX_SEED
            else None
        ),
        tags=(
            tags
            if isinstance(tags, list) and all(isinstance(tag, str) and len(tag) > 0 for tag in tags)
            else None
        ),
        duration_hours=run.duration_hours,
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
        )
        total = total_query.count()
        summary_query = apply_run_discovery_filters(
            scope_workspace_query(
                run_summary_query(db),
                Run.workspace_id,
                actor,
            ),
            filters,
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
    """Return bounded workspace-local facets for the current run filters."""
    filtered_query = apply_run_discovery_filters(
        scope_workspace_query(
            db.query(
                Run.id.label("id"),
                Run.run_metadata.label("metadata"),
                Run.operation_mode,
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
        buckets[field].append(RunFacetBucket(value=facet_value(field, value), count=count))
    for field in DISCOVERY_FACET_FIELDS:
        buckets[field].sort(key=lambda bucket: (-bucket.count, bucket.value))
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
    with performance_phase("db_fetch") as phase:
        scope = resolve_series_scope(
            db,
            actor,
            comparison.run_ids,
            missing_code="comparison_runs_not_found",
        )
        phase.annotate(run_count=len(scope.runs))
    runs_by_id = scope.runs_by_id
    catalog_fingerprint = scope.catalog_fingerprint
    input_revisions = list(scope.input_revisions)
    if (
        comparison.expected_revisions is not None
        and any(
            expected.expected_data_revision != runs_by_id[str(expected.run_id)].data_revision
            for expected in comparison.expected_revisions
        )
    ) or (
        comparison.expected_catalog_fingerprint is not None
        and comparison.expected_catalog_fingerprint != catalog_fingerprint
    ):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "comparison_revision_mismatch",
                "current_revisions": [item.model_dump(mode="json") for item in input_revisions],
                "current_catalog_fingerprint": catalog_fingerprint,
            },
            headers=NO_STORE,
        )
    identity = {
        "representation": "scientific-dataset-v2",
        "series_representation": comparison.series_representation,
        "request": comparison.model_dump(
            mode="json", exclude={"expected_revisions", "expected_catalog_fingerprint", "at_times"}
        ),
        "input_revisions": [item.model_dump(mode="json") for item in input_revisions],
        "catalog_fingerprint": catalog_fingerprint,
    }
    at_times = ComparisonAtTimes(comparison.at_times) if comparison.at_times else None
    treatments = (
        compare_treatments(db, comparison, scope.runs, active_workspace(actor).id)
        if comparison.group_by == "treatment"
        else None
    )
    if treatments is not None:
        identity["experiment_design"] = treatments.design
    metric_codes = tuple(comparison.metrics) if comparison.metrics is not None else None

    with performance_phase("db_fetch") as phase:
        definitions = scientific_metric_definitions(db)
        anchor_kind = comparison.event_anchor_kind
        growth_metric_codes = (
            frozenset(item["code"] for item in definitions if item["analysis_role"] == "biomass")
            if anchor_kind is MISSING and comparison.alignment == "relative"
            else frozenset()
        )
        prepared = prepare_series(
            db,
            actor,
            scope,
            SeriesSelection(
                run_ids=tuple(comparison.run_ids),
                qualities=normalize_quality_filter(
                    comparison.quality, default=DEFAULT_QUALITY_FILTER
                ),
                point_budget=comparison.max_points_per_series,
                metric_codes=metric_codes,
                alignment=comparison.alignment,
                event_anchor_kind=None if anchor_kind is MISSING else anchor_kind,
                occurrence=comparison.occurrence or "first",
                phase_filter=comparison.phase_filter,
                requested_unit=comparison.requested_unit,
            ),
            include_summary=True,
            collector=ComparisonCollectors(at_times, treatments)
            if at_times or treatments
            else None,
            growth_metric_codes=growth_metric_codes,
        )
        source_names = comparison_source_names(db, actor, prepared.series)
        prepared, assay_series = with_comparison_assays(db, prepared, treatments)
        phase.annotate(measurement_row_count=prepared.hydrated_measurement_count)

    transformation = performance_phase("python_transform")
    metric_categories = {item["code"]: item["measurement_category"] for item in definitions}
    anchor_origin = occurrence_origin = None
    if prepared.event_alignment is not None:
        identity["event_alignment"] = prepared.event_alignment.model_dump(mode="json")
        anchor_origin, occurrence_origin = comparison_anchor_origins(
            prepared.growth_anchor_metrics, comparison.occurrence
        )
        identity["anchor_origin"] = anchor_origin.model_dump(mode="json")
        identity["occurrence_origin"] = occurrence_origin.model_dump(mode="json")
    fingerprint = canonical_digest(identity, ASCII_COMPACT)
    warnings = [RunComparisonWarning(**vars(item)) for item in prepared.diagnostics]
    transformation.annotate(
        input_row_count=prepared.hydrated_measurement_count,
        output_series_count=len(prepared.series),
        output_point_count=prepared.retained_point_count,
    )
    series = [pack_comparison_series(item, source_names) for item in prepared.series]
    transformation.finish()

    if comparison.compatibility_mode == "strict":
        strict_warnings = [
            warning for warning in warnings if warning.code in STRICT_COMPATIBILITY_WARNING_CODES
        ]
        if strict_warnings:
            raise Refusal(
                RefusalKind.INVALID,
                "comparison_incompatible",
                message="Comparison compatibility check failed",
                warnings=[warning.model_dump(mode="json") for warning in strict_warnings],
            )

    with performance_phase("db_fetch"):
        events = read_cohort_events(db, comparison.run_ids, kinded_run_event_summary)
        runs = [_run_summary_from_model(run) for run in scope.runs]
        warnings.extend(
            RunComparisonWarning(**vars(item))
            for item in no_curated_measurement_diagnostics(
                db,
                actor,
                run_ids=comparison.run_ids,
                runs_with_points=set(prepared.runs_with_observations),
            )
        )

    with performance_phase("response_model_validation") as phase:
        treatment_times = (
            treatment_time_results(treatments.treatments, at_times, comparison.run_ids)
            if treatments and at_times
            else []
        )
        response = RunComparisonResponse(
            series_representation=comparison.series_representation,
            request=comparison,
            events=events,
            event_alignment=prepared.event_alignment,
            anchor_origin=anchor_origin,
            occurrence_origin=occurrence_origin,
            fingerprint=fingerprint,
            catalog_fingerprint=catalog_fingerprint,
            input_revisions=input_revisions,
            alignment=RunComparisonAlignment(
                mode=comparison.alignment,
                x_field=("timestamps" if comparison.alignment == "absolute" else "times"),
                interpolation="linear_bracketed" if treatments else "none",
            ),
            runs=runs,
            metrics=[
                RunComparisonMetric(
                    measurement_category=metric_categories.get(metric.variable_name),
                    variable_name=metric.variable_name,
                    variable_display_name=metric.variable_display_name,
                    units=list(metric.units),
                    run_ids=list(metric.run_ids),
                )
                for metric in prepared.metrics
            ],
            series=MISSING
            if treatments and not treatments.include_members
            else [RunComparisonSeries.model_validate(item) for item in series],
            assay_series=[pack_comparison_assay_series(item) for item in assay_series],
            missing_series=[
                RunComparisonMissingSeries(
                    run_id=item.run_id,
                    variable_name=item.variable_name,
                    descriptor=item.descriptor,
                    reason=item.reason,
                )
                for item in prepared.missing_series
            ],
            warnings=warnings,
            quality_filter=list(prepared.selection.qualities),
            quality_exclusions=list(prepared.quality_exclusions),
            eligibility_exclusions=list(prepared.eligibility_exclusions),
            at_time_results=[*treatment_times]
            if treatments
            else ([*at_times.results(comparison.run_ids)] if at_times else []),
            **(
                treatments.results(comparison.max_points_per_series, {c.n for c in treatment_times})
                if treatments
                else {}
            ),
        )
        phase.annotate(warning_count=len(response.warnings))
        return response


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
    identity = (
        f"{RUN_DETAIL_REPRESENTATION}:{run.id}:{run.data_revision}:"
        f"{run.updated_at.isoformat()}:{catalog_fingerprint}:{running_release()}:"
        f"{organism_stamp}:{citation_stamp}"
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

    return run_detail_read(db, actor, run, catalog_fingerprint=catalog_fingerprint)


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
    reason: str | None = Query(
        None,
        max_length=500,
        description="Why the run is being archived. Recorded in the audit trail.",
    ),
    key: str | None = Depends(optional_idempotency_key),
    actor: Principal = Depends(require_workspace_admin),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Archive a run. Nothing is hard-deleted, so the run stays restorable.

    ``reason`` is audit trail only, and optional on the wire so a client that predates
    the field can still archive.
    """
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
        body={"reason": reason},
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
        )
        phase.annotate(row_count=prepared.hydrated_measurement_count)
        warnings = run_data_warnings(db, actor, run_id)
        companions, assay_rows, censored_rows = read_run_companions(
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
    variables = [pack_run_data_variable(item) for item in prepared.series]
    assay_groups = pack_run_assay_groups(assay_rows)
    censored_groups = pack_run_assay_groups(censored_rows)

    units_by_metric: dict[str, set[str | None]] = {}
    for variable in prepared.series:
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
            variables=[RunDataVariable.model_validate(variable) for variable in variables],
            quality_filter=list(allowed_qualities),
            quality_exclusions=list(prepared.quality_exclusions),
            eligibility_exclusions=list(prepared.eligibility_exclusions),
            downsampled=downsampled,
            downsample_method="minmax" if downsampled else None,
            warnings=warnings,
        )


class _PreparedBundleResponse(FileResponse):
    """Release a private artifact even when delivery is cancelled before the first byte."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        from pathlib import Path

        scope = {
            **scope,
            "extensions": {
                key: value
                for key, value in scope.get("extensions", {}).items()
                if key != "http.response.pathsend"
            },
        }
        try:
            await super().__call__(scope, receive, send)
        finally:
            Path(self.path).unlink(missing_ok=True)  # noqa: ASYNC240 - one local unlink


@router.get(
    "/runs/{run_id}/export",
    response_class=FileResponse,
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
)
@limiter.limit(DATA_LIMIT)
def export_run_bundle(
    request: Request,
    run_id: str,
    include: str = Query(
        DEFAULT_COMPONENTS,
        description=f"Comma-separated bundle components: {', '.join(BUNDLE_COMPONENTS)}.",
    ),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Prepare a bounded run bundle in one snapshot, then release the database before delivery."""
    try:
        components = parse_bundle_components(include)
    except ValueError as exc:
        raise Refusal(RefusalKind.INVALID, "invalid_export_components", message=str(exc)) from exc
    path = None
    try:
        bind = db.get_bind()
        db.close()
        with scientific_read_session(bind) as snapshot:
            run = _get_scoped_run_or_404(snapshot, run_id, actor)
            filename = bundle_filename(run)
            path = prepare_run_bundle(snapshot, actor, run, components)
    except (BundleTooLarge, ScientificReadUnavailable, SourceChecksumMismatch) as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        code = (
            "run_export_too_large"
            if isinstance(exc, BundleTooLarge)
            else "source_checksum_mismatch"
            if isinstance(exc, SourceChecksumMismatch)
            else "scientific_read_unavailable"
        )
        raise HTTPException(
            status_code=413 if isinstance(exc, BundleTooLarge) else 503,
            detail={"code": code},
            headers={
                **NO_STORE,
                **({"Retry-After": "1"} if isinstance(exc, ScientificReadUnavailable) else {}),
            },
        ) from exc
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    return _PreparedBundleResponse(
        path,
        media_type="application/zip",
        filename=filename,
        headers=NO_STORE,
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
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), RunEvent.created_at.asc())
        .all()
    )

    return RunEventsResponse(
        run_id=str(run.id),
        events=[
            ClassifiedRunEventRead(
                **run_event_summary(event).model_dump(),
                event_kind=event.event_kind,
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
        handler=lambda context, scoped_id: update_run_phase_command(
            db, context, scoped_id, phase_id, phase_update
        ),
    )
