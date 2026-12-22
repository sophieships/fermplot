"""Bounded typed scientific queries over the shared series and prepared study services."""

from dataclasses import dataclass
from typing import TypedDict
from uuid import UUID

from fastapi import HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.quality import DEFAULT_QUALITY_FILTER, normalize_quality_filter
from app.core.study_limits import PLANNING_LIMITS, RESPONSE_DEFINITIONS
from app.db.database import (
    SCIENTIFIC_LOCK_TIMEOUT_MS,
    SCIENTIFIC_READ_TIMEOUT_MS,
    SCIENTIFIC_STATEMENT_TIMEOUT_MS,
)
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import FactorDefinition, MeasurementType
from app.schemas.auth import Principal
from app.schemas.prepared_study import MATRIX_CONTROL_FIELDS, PreparedSelection, PreparedStudy
from app.schemas.scientific_queries import (
    ELIGIBLE_OBSERVATION_CEILING,
    PAGE_MAX,
    PAYLOAD_BYTES,
    SERIES_DISCOVERED_LIMIT,
    SERIES_MAX_POINT_BUDGET,
    SERIES_METRIC_LIMIT,
    SERIES_MIN_POINT_BUDGET,
    SERIES_RETAINED_POINT_LIMIT,
    SERIES_RUN_LIMIT,
    CompareCapture,
    PreparedEstimate,
    PreparedQuery,
    QueryDiagnostic,
    QueryEstimateResponse,
    QueryLimits,
    QueryMissingSeries,
    QueryRefusal,
    QueryRevision,
    QueryRunContext,
    QuerySeries,
    RecomputeCommand,
    ResponsesQuery,
    ResponsesQueryResult,
    ResponsesRow,
    ScientificQuery,
    ScientificQueryResult,
    SeriesEstimate,
    SeriesQuery,
    SeriesQueryResult,
    TableQuery,
    TableQueryResult,
)
from app.schemas.series import SERIES_REPRESENTATION
from app.services.artifact_errors import CompareCaptureChanged
from app.services.channel_discovery import (
    DiscoveredSeriesCounts,
    count_discovered_series,
)
from app.services.experiments import visible_experiment
from app.services.prepared_study import page_matrix, prepare_cohort, project_matrix
from app.services.run_companions import read_cohort_events, read_cohort_phases, run_event_summary
from app.services.series_queries import (
    PreparedSeriesRead,
    SeriesScope,
    SeriesSelection,
    prepare_series,
    resolve_series_scope,
)

type CohortCache = dict[tuple[UUID, UUID, str, bool], PreparedStudy]


class QueryRefused(Refusal):
    """One typed query exceeded a ceiling; the whole operation is refused."""

    def __init__(
        self, refusals: list[QueryRefusal], *, kind: RefusalKind = RefusalKind.INVALID
    ) -> None:
        super().__init__(
            kind,
            "scientific_query_refused",
            headers=NO_STORE,
            refusals=[item.model_dump(mode="json") for item in refusals],
        )
        self.refusals = refusals


class _QueryTimeouts(TypedDict):
    statement_timeout_ms: int
    transaction_timeout_ms: int
    lock_timeout_ms: int


def _timeouts() -> _QueryTimeouts:
    return {
        "statement_timeout_ms": SCIENTIFIC_STATEMENT_TIMEOUT_MS,
        "transaction_timeout_ms": SCIENTIFIC_READ_TIMEOUT_MS,
        "lock_timeout_ms": SCIENTIFIC_LOCK_TIMEOUT_MS,
    }


def series_limits() -> QueryLimits:
    """Report the ceilings one series query is admitted under."""
    return QueryLimits(
        **_timeouts(),
        runs=SERIES_RUN_LIMIT,
        metrics=SERIES_METRIC_LIMIT,
        discovered_series=SERIES_DISCOVERED_LIMIT,
        point_budget_range=(SERIES_MIN_POINT_BUDGET, SERIES_MAX_POINT_BUDGET),
        retained_points=SERIES_RETAINED_POINT_LIMIT,
        eligible_observations=ELIGIBLE_OBSERVATION_CEILING,
    )


def prepared_limits() -> QueryLimits:
    """Report the ceilings one response or table query is admitted under."""
    return QueryLimits(
        **_timeouts(),
        runs=PLANNING_LIMITS["home_runs"],
        reference_runs=PLANNING_LIMITS["reference_runs"],
        responses=RESPONSE_DEFINITIONS,
        page_limit=PAGE_MAX,
    )


def _shape_refusals(query: SeriesQuery | PreparedQuery) -> list[QueryRefusal]:
    """Refuse an oversized selection from the request alone, before any read."""
    if isinstance(query, SeriesQuery):
        refusals = []
        if len(query.run_ids) > SERIES_RUN_LIMIT:
            refusals.append(
                QueryRefusal(
                    limit="series_runs", requested=len(query.run_ids), allowed=SERIES_RUN_LIMIT
                )
            )
        if query.metric_ids is not None and len(query.metric_ids) > SERIES_METRIC_LIMIT:
            refusals.append(
                QueryRefusal(
                    limit="series_metrics",
                    requested=len(query.metric_ids),
                    allowed=SERIES_METRIC_LIMIT,
                )
            )
        if query.acquisition_ids is not None and len(query.acquisition_ids) > (
            SERIES_DISCOVERED_LIMIT
        ):
            refusals.append(
                QueryRefusal(
                    limit="series_acquisitions",
                    requested=len(query.acquisition_ids),
                    allowed=SERIES_DISCOVERED_LIMIT,
                )
            )
        if not SERIES_MIN_POINT_BUDGET <= query.point_budget <= SERIES_MAX_POINT_BUDGET:
            refusals.append(
                QueryRefusal(
                    limit="series_point_budget",
                    requested=query.point_budget,
                    allowed=SERIES_MAX_POINT_BUDGET,
                )
            )
        return refusals

    refusals = []
    if query.run_ids is not None and len(query.run_ids) > PLANNING_LIMITS["home_runs"]:
        refusals.append(
            QueryRefusal(
                limit="prepared_home_runs",
                requested=len(query.run_ids),
                allowed=PLANNING_LIMITS["home_runs"],
            )
        )
    if len(query.reference_run_ids) > PLANNING_LIMITS["reference_runs"]:
        refusals.append(
            QueryRefusal(
                limit="prepared_reference_runs",
                requested=len(query.reference_run_ids),
                allowed=PLANNING_LIMITS["reference_runs"],
            )
        )
    if query.response_ids is not None and len(query.response_ids) > RESPONSE_DEFINITIONS:
        refusals.append(
            QueryRefusal(
                limit="prepared_responses",
                requested=len(query.response_ids),
                allowed=RESPONSE_DEFINITIONS,
            )
        )
    if not 1 <= query.limit <= PAGE_MAX:
        refusals.append(
            QueryRefusal(limit="prepared_page", requested=query.limit, allowed=PAGE_MAX)
        )
    return refusals


def resolve_metric_codes(db: Session, metric_ids: list[UUID] | None) -> list[str] | None:
    """Bind requested metric UUIDs to their exact catalogue codes, or refuse the whole set."""
    if metric_ids is None:
        return None
    codes = {
        identity: code
        for identity, code in db.execute(
            select(MeasurementType.id, MeasurementType.code).where(
                MeasurementType.id.in_(metric_ids)
            )
        ).all()
    }
    if set(codes) != set(metric_ids):
        raise HTTPException(404, detail={"code": "metric_not_found"}, headers=NO_STORE)
    return [codes[identity] for identity in metric_ids]


def _series_selection(query: SeriesQuery, metric_codes: list[str] | None) -> SeriesSelection:
    return SeriesSelection(
        run_ids=tuple(str(run_id) for run_id in query.run_ids),
        qualities=tuple(normalize_quality_filter(query.quality, default=DEFAULT_QUALITY_FILTER)),
        point_budget=query.point_budget,
        metric_codes=tuple(metric_codes) if metric_codes is not None else None,
        order_by_requested_metrics=True,
        acquisition_ids=tuple(query.acquisition_ids) if query.acquisition_ids is not None else None,
        alignment=query.alignment,
        event_anchor=query.event_anchor,
        event_anchor_kind=query.event_anchor_kind,
        occurrence=query.occurrence or "first",
        phase_filter=query.phase_filter,
        start_hours=query.start_hours,
        end_hours=query.end_hours,
    )


@dataclass(frozen=True)
class SeriesAdmission:
    """Everything one admitted series query needs, resolved before any extraction."""

    scope: SeriesScope
    selection: SeriesSelection
    metric_codes: list[str] | None
    counts: DiscoveredSeriesCounts | None
    refusals: tuple[QueryRefusal, ...]


def _discovery_refusals(counts: DiscoveredSeriesCounts) -> list[QueryRefusal]:
    refusals = []
    if counts.series_over_ceiling:
        refusals.append(
            QueryRefusal(
                limit="series_discovered",
                requested=counts.discovered_series,
                allowed=counts.series_ceiling,
            )
        )
    if counts.observations_over_ceiling:
        refusals.append(
            QueryRefusal(
                limit="eligible_observations",
                requested=counts.eligible_observations,
                allowed=counts.observation_ceiling,
            )
        )
    if (
        counts.retained_point_bound is not None
        and counts.retained_point_bound > SERIES_RETAINED_POINT_LIMIT
    ):
        refusals.append(
            QueryRefusal(
                limit="series_retained_points",
                requested=counts.retained_point_bound,
                allowed=SERIES_RETAINED_POINT_LIMIT,
            )
        )
    return refusals


def admit_series(db: Session, actor: Principal, query: SeriesQuery) -> SeriesAdmission:
    """Resolve visibility, then count discovery, before any observation is transferred.

    Run visibility is decided first so neither an oversized selection nor a metric
    identity becomes an existence hint for a caller who can see no runs. Discovery is
    skipped once the request shape alone is inadmissible.
    """
    refusals = _shape_refusals(query)
    scope = resolve_series_scope(
        db, actor, [str(run_id) for run_id in query.run_ids], missing_code="not_found"
    )
    metric_codes = resolve_metric_codes(db, query.metric_ids)
    selection = _series_selection(query, metric_codes)
    if refusals:
        return SeriesAdmission(scope, selection, metric_codes, None, tuple(refusals))
    counts = count_discovered_series(
        db,
        actor,
        run_ids=list(selection.run_ids),
        observation_ceiling=ELIGIBLE_OBSERVATION_CEILING,
        series_ceiling=SERIES_DISCOVERED_LIMIT,
        point_budget=selection.point_budget,
        metric_codes=metric_codes,
        acquisition_ids=list(selection.acquisition_ids)
        if selection.acquisition_ids is not None
        else None,
        start_hours=selection.start_hours,
        end_hours=selection.end_hours,
        phase_type=selection.phase_filter,
    )
    return SeriesAdmission(
        scope, selection, metric_codes, counts, tuple(_discovery_refusals(counts))
    )


def estimate_series(db: Session, actor: Principal, query: SeriesQuery) -> QueryEstimateResponse:
    """Count discovery without extraction and report every ceiling the query would hit."""
    admission = admit_series(db, actor, query)
    counts = admission.counts
    return QueryEstimateResponse(
        kind="series",
        admissible=not admission.refusals,
        limits=series_limits(),
        series=None
        if counts is None
        else SeriesEstimate(
            runs=len(query.run_ids),
            metrics=None if admission.metric_codes is None else len(admission.metric_codes),
            discovered_series=counts.discovered_series,
            eligible_observations=min(counts.eligible_observations, ELIGIBLE_OBSERVATION_CEILING),
            eligible_observations_over_ceiling=counts.observations_over_ceiling,
            point_budget=query.point_budget,
            projected_retained_points=counts.retained_point_bound,
        ),
        refusals=list(admission.refusals),
    )


def _prepared_selection(query: PreparedQuery) -> PreparedSelection:
    return PreparedSelection(
        run_ids=query.run_ids,
        reference_run_ids=query.reference_run_ids,
        response_ids=query.response_ids,
        limit=query.limit,
        offset=query.offset,
        sort_response_id=getattr(query, "sort_response_id", None),
        direction=getattr(query, "direction", "asc"),
        **{
            field: getattr(query, field)
            for field in MATRIX_CONTROL_FIELDS
            if field in query.model_fields_set
        },
    )


def _assert_visible_experiment(db: Session, actor: Principal, experiment_id: UUID) -> None:
    """Resolve study visibility before any count, hint or refusal diagnostic."""
    try:
        visible_experiment(db, active_workspace(actor).id, experiment_id)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise NotVisible() from exc
        raise


def _read_prepared(db: Session, actor: Principal, query: PreparedQuery) -> PreparedStudy:
    return _read_prepared_and_cohort(db, actor, query)[0]


def _read_prepared_and_cohort(
    db: Session,
    actor: Principal,
    query: PreparedQuery,
    *,
    by_treatment: bool = False,
    whole_cohort: bool = False,
    cohorts: CohortCache | None = None,
) -> tuple[PreparedStudy, PreparedStudy]:
    try:
        workspace_id = active_workspace(actor).id
        selection = _prepared_selection(query)
        key = (
            workspace_id,
            query.experiment_id,
            selection.model_dump_json(exclude_unset=True),
            whole_cohort,
        )
        cohort = cohorts.get(key) if cohorts is not None else None
        if cohort is None:
            cohort = prepare_cohort(
                db, workspace_id, query.experiment_id, selection, require_complete=whole_cohort
            )
            if cohorts is not None:
                cohorts[key] = cohort
        positions = None
        if by_treatment:
            factor = FactorDefinition
            positions = dict(
                db.execute(
                    select(factor.id, factor.position).where(
                        factor.workspace_id == workspace_id,
                        factor.experiment_id == query.experiment_id,
                    )
                ).all()
            )
        matrix = project_matrix(cohort, factor_positions=positions)
        return (matrix if whole_cohort else page_matrix(matrix)), cohort
    except HTTPException as exc:
        if exc.status_code == 404:
            raise NotVisible() from exc
        exc.headers = {**(exc.headers or {}), **NO_STORE}
        raise


def _cohort_refusals(prepared: PreparedStudy) -> list[QueryRefusal]:
    """Refuse a complete selected cohort larger than the interactive ceilings."""
    refusals = []
    if prepared.totals.home_runs > PLANNING_LIMITS["home_runs"]:
        refusals.append(
            QueryRefusal(
                limit="prepared_home_runs",
                requested=prepared.totals.home_runs,
                allowed=PLANNING_LIMITS["home_runs"],
            )
        )
    if prepared.totals.references > PLANNING_LIMITS["reference_runs"]:
        refusals.append(
            QueryRefusal(
                limit="prepared_reference_runs",
                requested=prepared.totals.references,
                allowed=PLANNING_LIMITS["reference_runs"],
            )
        )
    return refusals


def estimate_prepared(
    db: Session, actor: Principal, query: ResponsesQuery | TableQuery
) -> QueryEstimateResponse:
    """Report complete selected-cohort counts before any page is projected."""
    refusals = _shape_refusals(query)
    _assert_visible_experiment(db, actor, query.experiment_id)
    if refusals:
        return QueryEstimateResponse(
            kind=query.kind, admissible=False, limits=prepared_limits(), refusals=refusals
        )
    prepared = _read_prepared(db, actor, query)
    refusals.extend(_cohort_refusals(prepared))
    return QueryEstimateResponse(
        kind=query.kind,
        admissible=not refusals,
        limits=prepared_limits(),
        prepared=PreparedEstimate(
            home_runs=prepared.totals.home_runs,
            reference_runs=prepared.totals.references,
            responses=len(prepared.responses),
            page_limit=query.limit,
        ),
        refusals=refusals,
    )


def estimate_query(db: Session, actor: Principal, query: ScientificQuery) -> QueryEstimateResponse:
    """Estimate one typed query without extracting observations or projecting a page."""
    if isinstance(query, SeriesQuery):
        return estimate_series(db, actor, query)
    return estimate_prepared(db, actor, query)


def _bounded_json_response(payload: ScientificQueryResult) -> Response:
    """Serialize the result once, refuse above the byte ceiling, and send those bytes."""
    body = payload.model_dump_json().encode()
    if len(body) > PAYLOAD_BYTES:
        raise QueryRefused(
            [QueryRefusal(limit="payload_bytes", requested=len(body), allowed=PAYLOAD_BYTES)],
            kind=RefusalKind.TOO_LARGE,
        )
    return Response(content=body, media_type="application/json")


def _query_series(prepared: PreparedSeriesRead) -> list[QuerySeries]:
    return [
        QuerySeries(
            descriptor=item.descriptor,
            run_id=UUID(item.run_id),
            variable_name=item.variable_name,
            variable_display_name=item.variable_display_name,
            unit=item.unit,
            observation_origins=list(item.observation_origins),
            times=list(item.times),
            timestamps=list(item.timestamps),
            values=list(item.values),
            qualities=list(item.qualities),
            reading_notes=item.reading_notes,
            gap_after=list(item.gap_after),
            median_interval_hours=item.median_interval_hours,
            original_point_count=item.original_point_count,
            retained_point_count=item.retained_point_count,
            excluded_point_count=item.excluded_point_count,
            frame=item.frame,
            anchor_event_type=item.anchor_event_type,
        )
        for item in prepared.series
    ]


def build_series_result(
    db: Session,
    actor: Principal,
    query: SeriesQuery,
    *,
    expected_capture: CompareCapture | None = None,
) -> tuple[SeriesQueryResult, PreparedSeriesRead]:
    """Extract a bounded series payload and the evidence used to prepare it."""
    admission = admit_series(db, actor, query)
    revisions = [
        QueryRevision(run_id=item.run_id, data_revision=str(item.data_revision))
        for item in admission.scope.input_revisions
    ]
    if expected_capture is not None and (
        revisions != expected_capture.input_revisions
        or admission.scope.catalog_fingerprint != expected_capture.catalog_fingerprint
    ):
        raise CompareCaptureChanged()
    if admission.refusals:
        raise QueryRefused(list(admission.refusals))
    selection = admission.selection
    prepared = prepare_series(db, actor, admission.scope, selection)
    if (
        expected_capture is not None
        and prepared.event_alignment != expected_capture.event_alignment
    ):
        raise CompareCaptureChanged()
    if prepared.retained_point_count > SERIES_RETAINED_POINT_LIMIT:
        raise QueryRefused(
            [
                QueryRefusal(
                    limit="series_retained_points",
                    requested=prepared.retained_point_count,
                    allowed=SERIES_RETAINED_POINT_LIMIT,
                )
            ]
        )
    run_ids = [str(run_id) for run_id in query.run_ids]
    result = SeriesQueryResult(
        kind="series",
        series_representation=SERIES_REPRESENTATION,
        query=query,
        limits=series_limits(),
        catalog_fingerprint=prepared.catalog_fingerprint,
        catalogue_epoch=str(prepared.catalogue_epoch),
        input_revisions=revisions,
        runs=[
            QueryRunContext(
                run_id=UUID(item.run_id),
                origin_ts_utc=item.origin_ts_utc,
                origin_kind=item.origin_kind,
                view=item.view,
            )
            for item in prepared.runs
        ],
        reduction_algorithm=prepared.reduction_algorithm,
        reduction_version=prepared.reduction_version,
        point_budget=selection.point_budget,
        discovered_series=prepared.discovered_series_count,
        original_point_count=prepared.original_point_count,
        retained_point_count=prepared.retained_point_count,
        excluded_point_count=prepared.excluded_point_count,
        series=_query_series(prepared),
        missing_series=[
            QueryMissingSeries(
                run_id=UUID(item.run_id),
                variable_name=item.variable_name,
                descriptor=item.descriptor,
                reason=item.reason,
            )
            for item in prepared.missing_series
        ],
        diagnostics=[QueryDiagnostic(**vars(item)) for item in prepared.diagnostics],
        quality_filter=list(selection.qualities),
        events=(
            {
                UUID(key): value
                for key, value in read_cohort_events(db, run_ids, run_event_summary).items()
            }
            if query.include_events
            else None
        ),
        phases=(
            {UUID(key): value for key, value in read_cohort_phases(db, run_ids).items()}
            if query.include_phases
            else None
        ),
    )
    return result, prepared


def run_series_query(db: Session, actor: Principal, query: SeriesQuery) -> Response:
    """Serialize one bounded series result against its own byte ceiling."""
    result, _ = build_series_result(db, actor, query)
    return _bounded_json_response(result)


def _recompute_command(experiment_id: UUID, prepared: PreparedStudy) -> RecomputeCommand | None:
    """Name the explicit command that would refresh every cell this read cannot serve."""
    active = {response.id: response.spec_version_id for response in prepared.responses}
    run_ids = []
    spec_version_ids: dict[UUID, None] = {}
    for row in prepared.rows:
        stale = [cell for cell in row.cells if cell.freshness != "current"]
        if not stale:
            continue
        run_ids.append(row.id)
        for cell in stale:
            spec_version_ids[active[cell.response_id]] = None
    if not run_ids:
        return None
    return RecomputeCommand(
        path=f"/api/experiments/{experiment_id}/responses/recompute",
        run_ids=run_ids,
        spec_version_ids=list(spec_version_ids),
    )


def run_responses_query(db: Session, actor: Principal, query: ResponsesQuery) -> Response:
    """Read retained scalar cells only; a miss reports its state and its recompute command."""
    refusals = _shape_refusals(query)
    _assert_visible_experiment(db, actor, query.experiment_id)
    if refusals:
        raise QueryRefused(refusals)
    prepared = _read_prepared(db, actor, query)
    if cohort_refusals := _cohort_refusals(prepared):
        raise QueryRefused(cohort_refusals)
    result = ResponsesQueryResult(
        kind="responses",
        query=query,
        limits=prepared_limits(),
        experiment_id=prepared.experiment_id,
        experiment_name=prepared.experiment_name,
        record_revision=prepared.record_revision,
        context_revision=prepared.context_revision,
        catalogue_epoch=prepared.catalogue_epoch,
        active_plan_id=prepared.active_plan_id,
        active_plan_digest=prepared.active_plan_digest,
        cohort_complete=prepared.cohort_complete,
        over_capacity=prepared.over_capacity,
        totals=prepared.totals,
        responses=prepared.responses,
        specs=prepared.specs,
        rows=[
            ResponsesRow(
                id=row.id,
                name=row.name,
                data_revision=row.data_revision,
                archived=row.archived,
                membership=row.membership,
                reference_label=row.reference_label,
                cells=row.cells,
            )
            for row in prepared.rows
        ],
        recompute=_recompute_command(query.experiment_id, prepared),
    )
    return _bounded_json_response(result)


def build_prepared_study_and_cohort(
    db: Session,
    actor: Principal,
    query: PreparedQuery,
    *,
    by_treatment: bool = False,
    whole_cohort: bool = False,
    cohorts: CohortCache | None = None,
) -> tuple[PreparedStudy, PreparedStudy]:
    """Read a prepared matrix projection and every candidate run it was filtered from.

    Visibility is resolved before any refusal.
    """
    refusals = _shape_refusals(query)
    _assert_visible_experiment(db, actor, query.experiment_id)
    if refusals:
        raise QueryRefused(refusals)
    prepared, cohort = _read_prepared_and_cohort(
        db, actor, query, by_treatment=by_treatment, whole_cohort=whole_cohort, cohorts=cohorts
    )
    if cohort_refusals := _cohort_refusals(prepared):
        raise QueryRefused(cohort_refusals)
    return prepared, cohort


def run_table_query(db: Session, actor: Principal, query: TableQuery) -> Response:
    """Read one approved matrix page with its planned context columns."""
    refusals = _shape_refusals(query)
    _assert_visible_experiment(db, actor, query.experiment_id)
    if refusals:
        raise QueryRefused(refusals)
    prepared = _read_prepared(db, actor, query)
    if cohort_refusals := _cohort_refusals(prepared):
        raise QueryRefused(cohort_refusals)
    result = TableQueryResult(
        kind="table",
        query=query,
        limits=prepared_limits(),
        matrix=prepared,
        recompute=_recompute_command(query.experiment_id, prepared),
    )
    return _bounded_json_response(result)


def run_query(db: Session, actor: Principal, query: ScientificQuery) -> Response:
    """Execute one typed query under the caller's bounded scientific snapshot.

    The result is serialized once, against its own byte ceiling, and those exact bytes
    are the response body.
    """
    if isinstance(query, SeriesQuery):
        return run_series_query(db, actor, query)
    if isinstance(query, ResponsesQuery):
        return run_responses_query(db, actor, query)
    return run_table_query(db, actor, query)
