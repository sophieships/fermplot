"""Closed metadata-only choices for explicit response input bindings."""

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.core.listing import OffsetPaging
from app.core.measurement_category import MeasurementCategoryType
from app.core.quantity_kinds import QuantityKind
from app.core.run_event_limits import EVENT_TYPE_MAX
from app.core.run_status import RunStatusValue
from app.schemas.catalogue_readiness import RateApproval, RateUnitPin
from app.schemas.common import ClosedStrict, FiniteFloat, Revision
from app.schemas.series import NativeOrigin


class DiscoverySelection(ClosedStrict):
    """A bounded page or ordered complete selection of metadata identities."""

    ids: list[UUID] | None = Field(None, min_length=1, max_length=200)
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)

    @model_validator(mode="after")
    def validate_selected_ids(self) -> Self:
        """Reject duplicate identities and paging an explicit selection."""
        if self.ids is not None:
            if len(self.ids) != len(set(self.ids)):
                raise ValueError("Selected IDs must be unique")
            if self.offset != 0:
                raise ValueError("Explicit ID selection requires offset zero")
        return self


class ResponseInputStudy(ClosedStrict):
    """Study context identity consumed by one metadata discovery snapshot."""

    experiment_id: UUID
    record_revision: Revision
    context_revision: Revision


class ResponseInputRun(ClosedStrict):
    """A current member's labels and revisions without scientific aggregates."""

    id: UUID
    name: str = Field(max_length=255)
    data_revision: Revision
    status: RunStatusValue
    membership: Literal["home", "reference"]
    reference_id: UUID | None
    reference_label: str | None = Field(max_length=120)


class ResponseInputContext(ClosedStrict):
    """One current home or explicitly selected current reference in study context."""

    study: ResponseInputStudy
    run: ResponseInputRun


class _Page(OffsetPaging, ClosedStrict):
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=200)
    offset: int = Field(ge=0)
    selection_mode: Literal["page", "explicit"]


class ResponseInputRunPage(_Page):
    """Complete filtered run count and a bounded page or ordered selected members."""

    study: ResponseInputStudy
    runs: list[ResponseInputRun] = Field(max_length=200)


class ResponseAcquisition(ClosedStrict):
    """Recorded stream metadata that makes no metric or quality eligibility claim."""

    id: UUID
    run_id: UUID
    source_kind: Literal["timeseries", "assay"]
    identity_status: Literal["recorded", "legacy_proven"]
    native_origin: NativeOrigin
    instrument_label: str | None = Field(max_length=255)
    channel_label: str | None = Field(max_length=255)
    technical_replicate_label: str | None = Field(max_length=255)


class ResponseAcquisitionPage(_Page):
    """Recorded acquisitions from one scoped Run, independent of chart selection."""

    context: ResponseInputContext
    acquisitions: list[ResponseAcquisition] = Field(max_length=200)


class RunAcquisitionPage(_Page):
    """Recorded acquisitions of one visible run, outside any study context."""

    run_id: UUID
    acquisitions: list[ResponseAcquisition] = Field(max_length=200)


class ResponseEvent(ClosedStrict):
    """Recorded event identity and timestamp, including explicitly untimed events."""

    id: UUID
    event_type: str = Field(max_length=EVENT_TYPE_MAX)
    event_kind: str
    event_ts_utc: datetime | None
    time_source: str = Field(max_length=20)


class ResponseEventPage(_Page):
    """A bounded page or complete selected set of event metadata."""

    context: ResponseInputContext
    events: list[ResponseEvent] = Field(max_length=200)


class ResponsePhase(ClosedStrict):
    """Recorded phase bounds without resolving anchors or synthesizing coordinates."""

    id: UUID
    phase_type: str = Field(max_length=50)
    start_event_id: UUID | None
    end_event_id: UUID | None
    start_ts_utc: datetime | None
    end_ts_utc: datetime | None
    start_time_hours: FiniteFloat | None
    end_time_hours: FiniteFloat | None


class ResponsePhasePage(_Page):
    """A bounded page or complete selected set of recorded phase metadata."""

    context: ResponseInputContext
    phases: list[ResponsePhase] = Field(max_length=200)


class ResponseRateChoice(ClosedStrict):
    """An active reviewed fit/basis/result tuple with its consumed unit meaning."""

    approval: RateApproval
    relation: RateUnitPin


class SelectedMetric(ClosedStrict):
    """A selected global metric's label, classification and state."""

    id: UUID
    code: str
    display_name: str
    measurement_category: MeasurementCategoryType | None
    quantity_kind: QuantityKind | None = Field(default=None, exclude_if=lambda value: value is None)
    species: str | None = Field(default=None, exclude_if=lambda value: value is None)
    default_unit_id: UUID | None
    rate_choices: list[ResponseRateChoice] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    method: str | None
    basis: str | None
    wavelength: FiniteFloat | None
    assay_type: str | None
    is_timeseries: bool
    is_active: bool
    is_reviewed: bool
    updated_at: datetime


class SelectedMetricsRead(ClosedStrict):
    """All requested metric identities in supplied order from one catalogue snapshot."""

    metrics: list[SelectedMetric] = Field(min_length=1, max_length=12)
    catalogue_epoch: Revision
