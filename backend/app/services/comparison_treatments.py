"""Resolve and compute comparison lines for the treatments of one experiment."""

from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    Acquisition,
    AssayResult,
    Experiment,
    ExperimentReferenceRun,
    MeasurementChannel,
    MeasurementType,
    Run,
)
from app.schemas.experiment_design import TreatmentRead
from app.schemas.run_comparison_treatments import (
    MAX_TREATMENTS,
    TreatmentExclusion,
    TreatmentExclusionReason,
    TreatmentGrid,
    TreatmentLines,
    TreatmentPanel,
    TreatmentSummary,
    treatment_cap_refusal,
)
from app.schemas.runs import RunComparisonRequest
from app.schemas.series import SeriesDescriptor, SeriesSummary
from app.services.assay_reads import AssayReadings, assay_projection
from app.services.bracketed_linear import BracketedArray
from app.services.channel_fetch import EPOCH, MICROSECOND, NO_INSTANT, stored_channel_statement
from app.services.channel_series import ChannelSeriesIdentity, ChannelSeriesRead
from app.services.experiment_treatments import resolve_treatments
from app.services.treatment_statistics import t_quantile, treatment_grid, treatment_series
from app.services.treatment_summaries import treatment_summary

MAX_TREATMENT_READINGS = 4_320_000


def check_reading_limit(
    db: Session, run_ids: list[str], workspace_id: UUID, request: RunComparisonRequest | None = None
) -> None:
    at_metrics = {column.metric_code for column in request.at_times} if request else set()
    metrics = (
        None
        if request is None or request.metrics is None
        else {code for code in request.metrics if "\x00" not in code}
    )
    channel_metrics = None if metrics is None else sorted(metrics | at_metrics)
    channels = (
        stored_channel_statement(workspace_id, run_ids=run_ids, metric_codes=channel_metrics)
        .with_only_columns(func.coalesce(func.sum(MeasurementChannel.point_count), 0))
        .order_by(None)
        .scalar_subquery()
    )
    assays = (
        select(func.count())
        .select_from(AssayResult)
        .join(MeasurementType, MeasurementType.id == AssayResult.measurement_type_id)
        .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
        .where(AssayResult.run_id.in_(run_ids), ~assay_projection())
    )
    main = assays if metrics is None else assays.where(MeasurementType.code.in_(metrics))
    at_time = (
        assays.where(MeasurementType.code.in_(at_metrics)).scalar_subquery() if at_metrics else 0
    )
    if (
        db.execute(select(channels + main.scalar_subquery() + at_time)).scalar_one()
        > MAX_TREATMENT_READINGS
    ):
        if request is None:
            raise Refusal(
                RefusalKind.INVALID,
                "reference_readings",
                message=f"Reference comparisons allow {MAX_TREATMENT_READINGS:,} readings. "
                "Choose fewer runs.",
            )
        raise Refusal(
            RefusalKind.INVALID,
            "comparison_treatment_readings",
            message=f"Treatment comparisons can read up to {MAX_TREATMENT_READINGS:,} readings.",
            max_readings=MAX_TREATMENT_READINGS,
        )


def compare_treatments(
    db: Session, request: RunComparisonRequest, runs: Sequence[Run], workspace_id: UUID
) -> "ComparisonTreatments":
    """Resolve a single experiment and its current treatments before reading any series."""
    if request.alignment == "absolute":
        raise Refusal(
            RefusalKind.INVALID,
            "comparison_treatment_alignment",
            message="Treatment comparisons require elapsed time or event alignment.",
        )
    homes = {run.experiment_id for run in runs} - {None}
    memberships: dict[UUID, set[UUID]] = defaultdict(set)
    for run in runs:
        if run.experiment_id is not None:
            memberships[run.id].add(run.experiment_id)
    reference = ExperimentReferenceRun
    for run_id, experiment_id in db.execute(
        select(reference.run_id, reference.experiment_id).where(
            reference.workspace_id == workspace_id,
            reference.removed_at.is_(None),
            reference.run_id.in_([run.id for run in runs]),
        )
    ):
        memberships[run_id].add(experiment_id)
    common = set.intersection(*(memberships[run.id] for run in runs))
    candidates = common & homes or common
    if len(candidates) != 1:
        raise Refusal(
            RefusalKind.INVALID,
            "comparison_treatment_experiments",
            message="Each run must be a home or current reference run of one experiment.",
        )
    experiment_id = next(iter(candidates))
    treatments = resolve_treatments(
        db, experiment_id, [run.id for run in runs], workspace_id=workspace_id
    )
    if len(treatments) > MAX_TREATMENTS:
        raise treatment_cap_refusal()
    check_reading_limit(db, request.run_ids, workspace_id, request)
    revision = db.execute(
        select(Experiment.context_revision).where(
            Experiment.workspace_id == workspace_id, Experiment.id == experiment_id
        )
    ).scalar_one()
    return ComparisonTreatments(treatments, (str(experiment_id), revision), request)


@dataclass(slots=True)
class _ChannelReadings:
    times: NDArray[np.float64]
    values: NDArray[np.float64]
    summary: SeriesSummary | None = None


class TreatmentAssayReadings(AssayReadings):
    """Carry full-resolution assay readings and their native series summary."""

    summary: SeriesSummary | None = None


type _Readings = _ChannelReadings | TreatmentAssayReadings


class RunContribution(NamedTuple):
    """The one native series a run adds to a panel's lines, and that series' summary."""

    acquisition_id: UUID
    summary: SeriesSummary | None


class ComparisonTraces:
    """Collect matching full-resolution series before plot reduction."""

    def __init__(self, request: RunComparisonRequest | None = None) -> None:
        self.include_members = request.include_members if request else False
        self._metrics = set(request.metrics) if request and request.metrics is not None else None
        self._anchors: frozenset[str] | None = None
        self._panels: dict[TreatmentPanel, dict[UUID, dict[UUID, _Readings]]] = defaultdict(
            lambda: defaultdict(dict)
        )

    def _channel(self, identity: ChannelSeriesIdentity, anchored: bool) -> dict[UUID, _Readings]:
        assert identity.measurement_type_id is not None
        panel = TreatmentPanel(
            metric_code=identity.variable_name,
            metric_id=identity.measurement_type_id,
            metric_version=identity.measurement_type_version,
            unit_id=identity.unit_id,
            unit_symbol=identity.unit,
            method=identity.method,
            basis=identity.basis,
            source_kind="timeseries",
            frame="anchor_relative" if anchored else "run_relative",
        )
        return self._panels[panel][UUID(identity.run_id)]

    def read_channels(
        self, result: ChannelSeriesRead, anchors: dict[str, datetime], *, anchored: bool
    ) -> None:
        """Place channel readings, keeping unavailable readings as breaks."""
        self._anchors = frozenset(anchors) if anchored else None
        for series in result.series:
            identity, points = series.identity, series.points
            if self._metrics is not None and identity.variable_name not in self._metrics:
                continue
            readings = self._channel(identity, anchored)
            if anchored:
                anchor = anchors.get(identity.run_id)
                if anchor is None or points.missing_instant_count:
                    continue
                placed = points.instants != NO_INSTANT
                hours = (
                    (points.instants[placed] - (anchor - EPOCH) // MICROSECOND) / 1_000_000
                ) / 3600
                values, usable = points.value[placed], points.plottable[placed]
            else:
                hours, values, usable = points.time_hours, points.value, points.plottable
            readings[identity.acquisition.id] = _ChannelReadings(
                hours, np.where(usable, values, np.nan)
            )

    def set_channel_summary(
        self, identity: ChannelSeriesIdentity, summary: SeriesSummary | None, *, anchored: bool
    ) -> None:
        """Store the native summary used for the member's channel series."""
        readings = self._channel(identity, anchored)[identity.acquisition.id]
        assert isinstance(readings, _ChannelReadings)
        readings.summary = summary

    def add_assay(
        self, code: str, descriptor: SeriesDescriptor, readings: TreatmentAssayReadings | None
    ) -> None:
        """Register one native assay series, without readings when it is excluded.

        An excluded series still opens its panel, so its run is listed among the excluded runs.
        """
        acquisition = descriptor.acquisition
        assert descriptor.metric_id is not None
        panel = TreatmentPanel(
            metric_code=code,
            metric_id=descriptor.metric_id,
            metric_version=descriptor.metric_version,
            unit_id=descriptor.unit_id,
            unit_symbol=descriptor.unit_symbol,
            method=descriptor.method,
            basis=descriptor.basis,
            source_kind="assay",
            frame="anchor_relative" if self._anchors is not None else "run_relative",
        )
        series = self._panels[panel][acquisition.run_id]
        if readings is not None:
            series[acquisition.id] = readings

    def _trace(
        self, run_id: UUID, series: dict[UUID, _Readings], *, assay: bool
    ) -> tuple[BracketedArray, RunContribution] | TreatmentExclusionReason:
        if self._anchors is not None and str(run_id) not in self._anchors:
            return "no_anchor"
        usable = None
        for acquisition_id, readings in series.items():
            times, values = (
                readings.columns()
                if isinstance(readings, TreatmentAssayReadings)
                else (readings.times, readings.values)
            )
            trace = BracketedArray.build(times, values, capped=not assay)
            if np.isnan(trace.values).all():
                continue
            if usable is not None:
                return "multiple_series"
            usable = trace, RunContribution(acquisition_id, readings.summary)
        return usable if usable is not None else "no_readings"

    def panels(
        self,
    ) -> Iterator[
        tuple[
            TreatmentPanel,
            dict[UUID, tuple[BracketedArray, RunContribution] | TreatmentExclusionReason],
        ]
    ]:
        """Resolve one eligible trace per run and panel, or the reason it was withheld."""
        for panel, runs in self._panels.items():
            assay = panel.source_kind == "assay"
            traces = {
                run_id: self._trace(run_id, series, assay=assay) for run_id, series in runs.items()
            }
            yield panel, traces


class ComparisonTreatments(ComparisonTraces):
    """Collect full-resolution native series before reducing any plots.

    Attributes:
        treatments: The groups the runs belong to.
        design: The experiment and the revision of its design that set the groups.
        contributions: Contributing runs by panel ID, available after ``results``.
    """

    def __init__(
        self,
        treatments: list[TreatmentRead],
        design: tuple[str, int],
        request: RunComparisonRequest,
    ) -> None:
        self.treatments = treatments
        self.design = design
        super().__init__(request)
        self.contributions: dict[str, dict[UUID, RunContribution]] = {}

    def results(self, budget: int, time_counts: set[int]) -> TreatmentLines:
        """Return lines and summaries per panel and quantiles for all treatment cells."""
        grids, lines = [], []
        summaries: list[TreatmentSummary] = []
        counts = set(time_counts)
        for panel, traces in self.panels():
            assay = panel.source_kind == "assay"
            times = treatment_grid(
                [trace[0] for trace in traces.values() if isinstance(trace, tuple)],
                budget,
                assay=assay,
            )
            grid = np.asarray(times, dtype=np.float64)
            panel_id = canonical_digest(panel.model_dump(mode="json"), ASCII_COMPACT)
            grids.append(TreatmentGrid(panel_id=panel_id, panel=panel, times=times))
            contributions = self.contributions[panel_id] = {}
            for treatment in self.treatments:
                members, excluded, run_summaries = {}, [], []
                for run_id in treatment.run_ids:
                    trace = traces.get(run_id)
                    if trace is None:
                        trace = self._trace(run_id, {}, assay=assay)
                    if isinstance(trace, tuple):
                        members[run_id], contributions[run_id] = trace
                        if (run_summary := contributions[run_id].summary) is not None:
                            run_summaries.append(run_summary)
                    else:
                        excluded.append(TreatmentExclusion(run_id=run_id, reason=trace))
                lines.append(treatment_series(panel_id, treatment.id, grid, members, excluded))
                summary = treatment_summary(panel_id, treatment.id, run_summaries)
                summaries.append(summary)
                counts.update((summary.last.n, summary.min.n, summary.max.n, summary.mean.n))
        counts.update(n for line in lines for n in line.n)
        return TreatmentLines(
            treatments=self.treatments,
            treatment_grids=grids,
            treatment_series=lines,
            treatment_summaries=summaries,
            t_quantiles={n: t_quantile(n) for n in sorted(counts) if n > 1},
        )
