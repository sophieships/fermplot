"""The frozen results of a saved treatment comparison."""

from collections.abc import Iterable, Sequence
from datetime import datetime
from itertools import pairwise
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    Field,
    model_validator,
)

from app.core.quality import MeasurementQuality
from app.schemas.analysis_choice_records import DefaultOrigin
from app.schemas.common import (
    Closed,
    Digest,
    FiniteFloat,
    Revision,
)
from app.schemas.experiment_design import TreatmentRead
from app.schemas.run_comparison_treatments import (
    ComparisonTimeReason,
    TreatmentGrid,
    TreatmentSeries,
    TreatmentSummary,
    TreatmentTimeResult,
)
from app.schemas.runs import (
    ComparisonRequestOrigin,
    RunComparisonAlignment,
    RunComparisonMetric,
    RunComparisonMissingSeries,
    RunComparisonWarning,
    RunEligibilityExclusion,
    RunQualityExclusion,
)
from app.schemas.scientific_queries import QueryRevision
from app.schemas.series import (
    AcquisitionRead,
    EventAlignment,
    SeriesSummary,
    SeriesView,
    SourceEvidence,
)
from app.schemas.treatment_comparison_specs import (
    TreatmentComparisonDisplay,
    TreatmentComparisonRequest,
)


class ComparedExperiment(Closed):
    """The experiment whose design grouped the runs, as it stood at capture."""

    id: UUID
    name: str
    context_revision: Revision


class ComparedRun(Closed):
    """One compared run, the name it had at capture and the clock its readings were placed on."""

    id: UUID
    name: str
    data_revision: Revision
    origin_ts_utc: datetime | None
    origin_kind: str | None
    view: SeriesView


class RunSummaryInput(Closed):
    """The native summary one run adds to a panel, or null when no good reading has one."""

    run_id: UUID
    acquisition_id: UUID
    summary: SeriesSummary | None


class PanelSummaryInputs(Closed):
    """The runs that contribute to one panel's lines and summaries."""

    panel_id: str
    members: list[RunSummaryInput]


class TimeInputIdentity(Closed):
    """The scientific identity that lets nearest readings be pooled."""

    source_kind: Literal["timeseries", "assay"]
    metric_version: int | None
    unit_id: UUID | None
    method: str | None
    basis: str | None


class RunTimeInput(Closed):
    """One run's nearest reading for a requested time.

    ``identity`` is a position in the column's ``identities``, set when there is a value.
    """

    run_id: UUID
    series_count: int = Field(ge=0)
    acquisition_id: UUID | None
    unit: str | None
    value: FiniteFloat | None
    observation_hours: FiniteFloat | None
    distance_hours: FiniteFloat | None
    tie_count: int = Field(ge=0)
    reason: ComparisonTimeReason | None
    identity: int | None = Field(ge=0)


class ColumnTimeInputs(Closed):
    """Every compared run's nearest reading for one requested time."""

    metric_code: str
    requested_hours: FiniteFloat
    identities: list[TimeInputIdentity]
    cells: list[RunTimeInput]


class ComparedAcquisition(AcquisitionRead):
    """A contributing acquisition and where its readings came from.

    ``data_source_ids`` name the retained sources it was parsed from. ``manual_entry_ids``
    name the entries of an acquisition recorded by hand, which has no source to digest.
    """

    data_source_ids: list[UUID]
    manual_entry_ids: list[UUID]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _ascending(values: Sequence[float]) -> bool:
    return all(left < right for left, right in pairwise(values))


class TreatmentComparisonPayload(Closed):
    """The exact grouped results Compare displayed, with the values and sources behind them."""

    kind: Literal["treatment_comparison:v1"]
    schema_version: Literal[1] = 1
    request: TreatmentComparisonRequest
    display: TreatmentComparisonDisplay
    calculation_version: int = Field(ge=1)
    fingerprint: Digest
    catalog_fingerprint: Digest
    catalog_rows_fingerprint: Digest
    catalogue_epoch: Revision
    experiment: ComparedExperiment
    input_revisions: list[QueryRevision]
    runs: list[ComparedRun]
    metrics: list[RunComparisonMetric]
    alignment: RunComparisonAlignment
    event_alignment: EventAlignment | None
    anchor_origin: ComparisonRequestOrigin | DefaultOrigin | None
    occurrence_origin: ComparisonRequestOrigin | DefaultOrigin | None
    treatments: list[TreatmentRead]
    treatment_grids: list[TreatmentGrid]
    treatment_series: list[TreatmentSeries]
    treatment_summaries: list[TreatmentSummary]
    t_quantiles: dict[int, FiniteFloat]
    at_time_results: list[TreatmentTimeResult]
    summary_inputs: list[PanelSummaryInputs]
    time_inputs: list[ColumnTimeInputs]
    acquisitions: list[ComparedAcquisition]
    sources: list[SourceEvidence]
    missing_series: list[RunComparisonMissingSeries]
    quality_filter: Annotated[list[MeasurementQuality], Field(min_length=1)]
    quality_exclusions: list[RunQualityExclusion]
    eligibility_exclusions: list[RunEligibilityExclusion]
    warnings: list[RunComparisonWarning]
    retained_point_count: int = Field(ge=0)

    @property
    def has_drawn_line(self) -> bool:
        """Report whether a drawn panel has at least one line position with a value."""
        return any(
            mean is not None
            for line in self.treatment_series
            if line.panel_id in self.display.panel_ids
            for mean in line.mean
        )

    @model_validator(mode="after")
    def _runs_agree(self) -> Self:
        """Refuse a payload whose parts name different runs or repeat a membership."""
        runs = [UUID(run_id) for run_id in self.request.run_ids]
        _require(
            [item.run_id for item in self.input_revisions] == runs
            and [(item.id, item.data_revision) for item in self.runs]
            == [(item.run_id, item.data_revision) for item in self.input_revisions],
            "The request, runs and input revisions must name the same runs in order",
        )
        members = [run_id for item in self.treatments for run_id in item.run_ids]
        _require(
            len(members) == len(runs) and set(members) == set(runs),
            "Every compared run must belong to exactly one treatment",
        )
        return self

    @model_validator(mode="after")
    def _panels_agree(self) -> Self:
        """Refuse lines and summaries that disagree with their grid, runs or inputs."""
        panels = [grid.panel_id for grid in self.treatment_grids]
        _require(len(set(panels)) == len(panels), "Each panel must appear once")
        _require(set(self.display.panel_ids) <= set(panels), "A drawn panel has no computed result")
        cells = [(panel_id, item.id) for panel_id in panels for item in self.treatments]
        _require(
            [(item.panel_id, item.treatment_id) for item in self.treatment_series] == cells
            and [(item.panel_id, item.treatment_id) for item in self.treatment_summaries] == cells,
            "Each panel needs one line and one summary per treatment, in order",
        )
        _require(
            [item.panel_id for item in self.summary_inputs] == panels,
            "Each panel needs its summary inputs, in order",
        )
        grids = {grid.panel_id: grid.times for grid in self.treatment_grids}
        _require(all(_ascending(times) for times in grids.values()), "Grid times must increase")
        treatments = {item.id: item for item in self.treatments}
        inputs = {
            panel.panel_id: {item.run_id: item.summary for item in panel.members}
            for panel in self.summary_inputs
        }
        contributing: dict[str, int] = dict.fromkeys(panels, 0)
        for line, summary in zip(self.treatment_series, self.treatment_summaries, strict=True):
            self._check_line(line, len(grids[line.panel_id]))
            _require(
                sorted([*line.run_ids, *(item.run_id for item in line.excluded_runs)])
                == sorted(treatments[line.treatment_id].run_ids),
                "A line must include or exclude each run of its treatment once",
            )
            members = inputs[line.panel_id]
            _require(members.keys() >= set(line.run_ids), "A contributing run has no input")
            contributing[line.panel_id] += len(line.run_ids)
            summaries = [value for run_id in line.run_ids if (value := members[run_id]) is not None]
            _require(
                summary.last.n == sum(value.last is not None for value in summaries)
                and {summary.min.n, summary.max.n, summary.mean.n} == {len(summaries)},
                "A treatment summary must count the run summaries it was computed from",
            )
        _require(
            all(
                len(panel.members) == len(inputs[panel.panel_id]) == contributing[panel.panel_id]
                for panel in self.summary_inputs
            ),
            "Summary inputs must belong to a contributing run",
        )
        _require(
            self.retained_point_count == sum(len(line.mean) for line in self.treatment_series),
            "retained_point_count must count the saved line positions",
        )
        return self

    @staticmethod
    def _check_line(line: TreatmentSeries, length: int) -> None:
        columns = (line.n, line.mean, line.sd, line.min, line.max)
        _require(
            {len(column) for column in columns} == {length},
            "A line's columns must match its grid",
        )
        _require(
            all(
                0 <= n <= len(line.run_ids)
                and (mean is not None) == (n > 0)
                and {value is not None for value in (sd, low, high)} == {n > 1}
                for n, mean, sd, low, high in zip(*columns, strict=True)
            ),
            "A line's counts must agree with its statistics",
        )

    @model_validator(mode="after")
    def _times_agree(self) -> Self:
        """Refuse requested-time results that disagree with the readings behind them."""
        columns = [(item.metric_code, item.requested_hours) for item in self.request.at_times]
        _require(
            [(item.metric_code, item.requested_hours) for item in self.time_inputs] == columns
            and [
                (item.metric_code, item.requested_hours, item.treatment_id)
                for item in self.at_time_results
            ]
            == [(*column, item.id) for column in columns for item in self.treatments],
            "Each requested time needs its inputs and one result per treatment, in order",
        )
        runs = [item.id for item in self.runs]
        results = iter(self.at_time_results)
        for column in self.time_inputs:
            _require(
                [cell.run_id for cell in column.cells] == runs,
                "Each requested time needs one cell per run, in order",
            )
            cells = {str(cell.run_id): cell for cell in column.cells}
            _require(
                all(
                    (cell.value is None) == (cell.reason is not None) == (cell.identity is None)
                    and (cell.identity is None or cell.identity < len(column.identities))
                    for cell in column.cells
                ),
                "A cell has a value and its identity, or a reason",
            )
            for treatment in self.treatments:
                result = next(results)
                excluded = {item.run_id for item in result.excluded_runs}
                used = [
                    cells[str(run_id)]
                    for run_id in treatment.run_ids
                    if str(run_id) not in excluded
                ]
                _require(
                    excluded <= {str(run_id) for run_id in treatment.run_ids}
                    and result.n == len(used)
                    and all(cell.value is not None for cell in used)
                    and len({cell.identity for cell in used}) <= 1,
                    "A requested time must pool the runs it does not exclude",
                )
        return self

    @model_validator(mode="after")
    def _intervals_can_be_drawn(self) -> Self:
        """Refuse a payload without the t quantile of one of its sample sizes."""
        counts = {n for line in self.treatment_series for n in line.n}
        counts.update(
            statistic.n
            for item in self.treatment_summaries
            for statistic in (item.last, item.min, item.max, item.mean)
        )
        counts.update(item.n for item in self.at_time_results)
        _require(
            {n for n in counts if n > 1} <= self.t_quantiles.keys(),
            "Each sample size above one needs its t quantile",
        )
        return self

    @model_validator(mode="after")
    def _provenance_resolves(self) -> Self:
        """Refuse a contributing reading without a named acquisition and its origin."""
        owners = {item.id: item.run_id for item in self.acquisitions}
        _require(len(owners) == len(self.acquisitions), "Each acquisition must appear once")
        used = set(self._contributing_acquisitions())
        _require(
            used == set(owners.items()),
            "The acquisitions must be those that contribute, under the run they belong to",
        )
        sources = {item.data_source_id for item in self.sources}
        _require(
            len(sources) == len(self.sources)
            and sources
            == {source for item in self.acquisitions for source in item.data_source_ids},
            "The sources must be those the acquisitions were parsed from",
        )
        _require(
            all(item.data_source_ids or item.manual_entry_ids for item in self.acquisitions),
            "An acquisition needs a source or a manual entry",
        )
        return self

    def _contributing_acquisitions(self) -> Iterable[tuple[UUID, UUID]]:
        for panel in self.summary_inputs:
            for member in panel.members:
                yield member.acquisition_id, member.run_id
        for column in self.time_inputs:
            for cell in column.cells:
                if cell.acquisition_id is not None:
                    yield cell.acquisition_id, cell.run_id
                else:
                    _require(cell.value is None, "A value needs its acquisition")
