"""Compute one run comparison for the live endpoint and for saved treatment evidence."""

from dataclasses import dataclass
from typing import cast

from pydantic import MISSING
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.core.performance import performance_phase
from app.core.quality import DEFAULT_QUALITY_FILTER, normalize_quality_filter
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import Run
from app.schemas.auth import Principal
from app.schemas.data_revision import RunDataRevision
from app.schemas.run_comparison_treatments import TreatmentLines, TreatmentTimeResult
from app.schemas.run_series import RunComparisonSeries
from app.schemas.runs import (
    MAX_SEED,
    MIN_SEED,
    RunComparisonAlignment,
    RunComparisonMetric,
    RunComparisonMissingSeries,
    RunComparisonRequest,
    RunComparisonResponse,
    RunComparisonWarning,
    RunSummary,
)
from app.services.audit_snapshots import AnalysisWarningCode
from app.services.comparison_assays import with_comparison_assays
from app.services.comparison_at_time import ComparisonAtTimes, TimeCell
from app.services.comparison_collectors import (
    COMPARISON_CALCULATION_VERSION,
    ComparisonCollectors,
)
from app.services.comparison_treatments import ComparisonTreatments, compare_treatments
from app.services.event_anchors import comparison_anchor_origins
from app.services.run_companions import kinded_run_event_summary, read_cohort_events
from app.services.run_discovery import DISCOVERY_STRING_FIELDS, MAX_DOUBLE_PRECISION
from app.services.run_series_wire import pack_comparison_assay_series, pack_comparison_series
from app.services.scientific_catalog import scientific_metric_definitions
from app.services.series_diagnostics import no_curated_measurement_diagnostics
from app.services.series_queries import (
    PreparedSeriesRead,
    SeriesSelection,
    comparison_source_names,
    prepare_series,
    resolve_series_scope,
)
from app.services.treatment_summaries import treatment_time_results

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


class ComparisonRevisionMismatch(Refusal):
    """The runs or the catalog changed since the caller read the comparison."""

    def __init__(self, revisions: list[RunDataRevision], catalog_fingerprint: str) -> None:
        super().__init__(
            RefusalKind.CONFLICT,
            "comparison_revision_mismatch",
            headers=NO_STORE,
            current_revisions=[item.model_dump(mode="json") for item in revisions],
            current_catalog_fingerprint=catalog_fingerprint,
        )


@dataclass(frozen=True)
class RunComparison:
    """A comparison response with the identity and native readings it was computed from.

    Attributes:
        response: What the live endpoint returns.
        identity: The document ``response.fingerprint`` digests.
        prepared: The prepared series and assay diagnostics.
        lines: The grouped results, for a treatment comparison.
        times: The grouped nearest readings, for a treatment comparison.
        treatments: The treatment collector, for a treatment comparison.
        time_cells: The nearest reading of each run for each requested time.
    """

    response: RunComparisonResponse
    identity: dict[str, object]
    prepared: PreparedSeriesRead
    lines: TreatmentLines | None
    times: list[TreatmentTimeResult]
    treatments: ComparisonTreatments | None
    time_cells: list[TimeCell]

    def fingerprint_with_members(self) -> str:
        """Return the fingerprint of these results when the request also asks for members.

        Member series are drawn beside a treatment comparison and change none of its results.
        """
        request = cast(dict[str, object], self.identity["request"])
        return canonical_digest(
            {**self.identity, "request": {**request, "include_members": True}}, ASCII_COMPACT
        )


def run_summary_from_model(run: Run) -> RunSummary:
    """Summarize one compared run, leaving out metadata of an unexpected type."""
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


def build_run_comparison(
    db: Session, actor: Principal, comparison: RunComparisonRequest, *, missing_code: str
) -> RunComparison:
    """Compare the actor's runs in the caller's snapshot.

    ``missing_code`` names the refusal of a hidden or absent run, which each route declares.

    Raises:
        ComparisonRevisionMismatch: A run or the catalog differs from the expected pins.
        Refusal: A run is hidden, or the comparison is incompatible or above a limit.
    """
    with performance_phase("db_fetch") as phase:
        scope = resolve_series_scope(
            db,
            actor,
            comparison.run_ids,
            missing_code=missing_code,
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
        raise ComparisonRevisionMismatch(input_revisions, catalog_fingerprint)
    identity: dict[str, object] = {
        "representation": "scientific-dataset-v2",
        "calculation_version": COMPARISON_CALCULATION_VERSION,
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
        runs = [run_summary_from_model(run) for run in scope.runs]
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
        time_cells = at_times.results(comparison.run_ids) if at_times else []
        treatment_times = (
            treatment_time_results(treatments.treatments, comparison.at_times, time_cells)
            if treatments
            else []
        )
        lines = (
            treatments.results(comparison.max_points_per_series, {c.n for c in treatment_times})
            if treatments
            else None
        )
        response = RunComparisonResponse(
            series_representation=comparison.series_representation,
            request=comparison,
            events=events,
            event_alignment=prepared.event_alignment,
            anchor_origin=anchor_origin,
            occurrence_origin=occurrence_origin,
            calculation_version=COMPARISON_CALCULATION_VERSION,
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
            else [cell.result for cell in time_cells],
            **(lines or {}),
        )
        phase.annotate(warning_count=len(response.warnings))
        return RunComparison(
            response=response,
            identity=identity,
            prepared=prepared,
            lines=lines,
            times=treatment_times,
            treatments=treatments,
            time_cells=time_cells,
        )
