"""The definition of a saved treatment comparison: its request, display and capture."""

from typing import Any, Literal, Self

from pydantic import (
    MISSING,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    model_validator,
)

from app.core.artifact_vocabulary import TITLE_MAX
from app.core.payload_limits import REPORT_CHART_PANEL_LIMIT
from app.core.quality import MeasurementQuality
from app.schemas.choice_coverage import choice_bearing
from app.schemas.common import (
    Closed,
    Digest,
    FiniteFloat,
    JsonInteger,
    ResponseModel,
    allow_omitted_response_fields,
)
from app.schemas.run_comparison_treatments import (
    MAX_TREATMENT_RUNS,
)
from app.schemas.runs import (
    RunComparisonCompatibilityMode,
    RunComparisonRequest,
    RunComparisonTimeRequest,
)
from app.schemas.scientific_queries import QueryRevision
from app.schemas.series import (
    EventKindCode,
    EventOccurrence,
)

MAX_OVERLAY_PANELS = 2


@choice_bearing()
class TreatmentComparisonRequest(Closed, ResponseModel):
    """The treatment comparison Compare requested, without its transport fields.

    Compare validates and normalizes every field, so a saved request can name nothing the
    live comparison refuses.
    """

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields(
            "at_times", "event_anchor_kind", "occurrence"
        )
    )

    run_ids: list[str] = Field(min_length=1, json_schema_extra={"maxItems": MAX_TREATMENT_RUNS})
    metrics: list[str] | None = None
    alignment: Literal["relative"] = "relative"
    max_points_per_series: JsonInteger = Field(default=1000, ge=10, le=10000)
    quality: list[MeasurementQuality] | None = None
    event_anchor_kind: EventKindCode | None | MISSING = MISSING
    occurrence: EventOccurrence | None = Field(default=None, exclude_if=lambda value: value is None)
    phase_filter: str | None = None
    requested_unit: str | None = None
    compatibility_mode: RunComparisonCompatibilityMode = "warn"
    at_times: list[RunComparisonTimeRequest] = Field(
        default_factory=list, max_length=32, exclude_if=lambda value: not value
    )

    @model_validator(mode="wrap")
    @classmethod
    def _normalize_as_compare(cls, value: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        request = handler(value)
        live = request.live_request()
        return request.model_copy(update={name: getattr(live, name) for name in cls.model_fields})

    def live_request(self) -> RunComparisonRequest:
        """Return the live request that computes this comparison."""
        return RunComparisonRequest.model_validate(
            {
                **{name: getattr(self, name) for name in type(self).model_fields},
                "series_representation": "acquisition-v2",
                "group_by": "treatment",
            }
        )


class TreatmentSummaryColumn(Closed, ResponseModel):
    """One statistic column of the comparison's summary table."""

    model_config = ConfigDict(json_schema_extra=allow_omitted_response_fields("requested_hours"))

    metric_code: str = Field(min_length=1)
    aggregation: Literal["last", "min", "max", "mean", "at_t"]
    requested_hours: FiniteFloat | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def _only_a_time_column_has_hours(self) -> Self:
        if (self.aggregation == "at_t") != (self.requested_hours is not None):
            raise ValueError("requested_hours belongs to an at_t column, and only to it")
        return self


class TreatmentComparisonDisplay(Closed):
    """How Compare drew the reviewed treatment results.

    ``panel_ids`` lists the drawn panels in order. The saved results keep every computed
    panel, so a panel left out here was computed and not drawn.
    """

    spread: Literal["sd", "ci", "range"]
    units: Literal["strict", "warn"]
    view: Literal["grid", "overlay"]
    panel_ids: list[Digest] = Field(min_length=1, max_length=REPORT_CHART_PANEL_LIMIT)
    summary_columns: list[TreatmentSummaryColumn] = Field(max_length=64)

    @model_validator(mode="after")
    def _panels_are_drawn_once(self) -> Self:
        if len(set(self.panel_ids)) != len(self.panel_ids):
            raise ValueError("panel_ids must not repeat a panel")
        if self.view == "overlay" and len(self.panel_ids) > MAX_OVERLAY_PANELS:
            raise ValueError(f"An overlay draws at most {MAX_OVERLAY_PANELS} panels")
        return self


class TreatmentComparisonCapture(Closed, ResponseModel):
    """The identity of the comparison the reader reviewed, as the live response reported it.

    ``fingerprint`` leaves out the requested times, so ``at_times`` repeats them.
    """

    model_config = ConfigDict(json_schema_extra=allow_omitted_response_fields("at_times"))

    fingerprint: Digest
    catalog_fingerprint: Digest
    input_revisions: list[QueryRevision] = Field(min_length=1, max_length=MAX_TREATMENT_RUNS)
    at_times: list[RunComparisonTimeRequest] = Field(
        default_factory=list, max_length=32, exclude_if=lambda value: not value
    )


def _check_display(
    request: TreatmentComparisonRequest, display: TreatmentComparisonDisplay
) -> None:
    requested = {(column.metric_code, column.requested_hours) for column in request.at_times}
    if any(
        column.aggregation == "at_t"
        and (column.metric_code, column.requested_hours) not in requested
        for column in display.summary_columns
    ):
        raise ValueError("Each at_t summary column must be one of the request's at_times")


class TreatmentComparisonSpec(Closed, ResponseModel):
    """A reviewed treatment comparison, how it was drawn and the inputs it was drawn from."""

    kind: Literal["treatment_comparison:v1"]
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    request: TreatmentComparisonRequest
    display: TreatmentComparisonDisplay
    capture: TreatmentComparisonCapture

    @model_validator(mode="after")
    def _parts_describe_one_comparison(self) -> Self:
        if [str(item.run_id) for item in self.capture.input_revisions] != self.request.run_ids:
            raise ValueError("capture.input_revisions must match request.run_ids in order")
        if self.capture.at_times != self.request.at_times:
            raise ValueError("capture.at_times must match request.at_times in order")
        _check_display(self.request, self.display)
        return self
