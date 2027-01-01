from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from app.core.assay_rows import Censoring
from app.core.response_job_status import ResponseFailureCode
from app.schemas.audit import ChangeReasonPayload
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.catalogue_readiness import RateApproval
from app.schemas.common import Closed, Digest, Revision
from app.schemas.experiment_responses import ResponseSpec
from app.schemas.prepared_study import FreshnessReason, JobStateName
from app.schemas.rate_interval import RateInterval
from app.schemas.response_templates import HarvestTiterTemplate
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.retained_inputs import RetainedScalarResult, RetainedWindow
from app.schemas.scientific_specs import IntervalWindow, ScientificSpecV1
from app.schemas.series import AcquisitionRead

QuantityName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class QuantityPlotData(Closed):
    points: list[tuple[float, float]]
    limits: list[tuple[float, float, Censoring]]
    reading_count: int


class QuantitySeries(QuantityPlotData):
    harvest_titer: bool
    metric_id: UUID
    name: str
    species: str | None
    quantity_kind: str | None
    acquisition: AcquisitionRead
    unit_id: UUID
    unit: str | None
    assay_method: str | None
    log_rate: RateApproval | None
    suggested: IntervalWindow | None
    clock_gap: bool = Field(default=False, exclude_if=lambda v: not v)
    nonpositive_excluded: int
    budget_exceeded: bool
    starts_at_first_reading: bool
    od_valid_max: float | None
    event_tolerance_hours: float


class QuantityInputs(Closed):
    inoculation_hours: float | None
    harvest_titer: HarvestTiterTemplate
    data_revision: Revision
    series: list[QuantitySeries]
    calculation_units: dict[str, UUID] = Field(default_factory=dict)


class QuantitySelection(Closed):
    unit_id: UUID
    suggested: IntervalWindow | None


class DeclareQuantity(Closed):
    action: Literal["declare"]
    name: QuantityName
    spec: ResponseSpec
    review: Digest
    selection: QuantitySelection | None = None


class EditQuantity(ChangeReasonPayload, Closed):
    action: Literal["edit"]
    current_job_id: UUID
    name: QuantityName
    spec: ResponseSpec
    review: Digest
    selection: QuantitySelection | None = None


class RemoveQuantity(ChangeReasonPayload, Closed):
    action: Literal["remove"]
    current_job_id: UUID


class RecomputeQuantity(Closed):
    action: Literal["recompute"]
    current_job_id: UUID


QuantityCommand = DeclareQuantity | EditQuantity | RemoveQuantity | RecomputeQuantity


class QuantityValue(Closed):
    spec: ScientificSpecV1
    unit: str | None
    window: RetainedWindow
    metric: str
    acquisition: AcquisitionRead | None
    doubling_time_hours: float | None
    result: RetainedScalarResult
    interval: RateInterval | None
    resolver_exclusions: dict[str, int]


class BalanceReading(Closed):
    metric: str
    acquisition: AcquisitionRead | None
    window: RetainedWindow
    resolver_exclusions: dict[str, int]


class BalanceValue(Closed):
    convention_version: int
    spec: ScientificSpecV2
    inputs: dict[str, BalanceReading]
    result: RetainedBalanceResult
    interval: RateInterval | None
    doubling_time_hours: float | None


class QuantityPreview(Closed):
    data_revision: Revision
    review: Digest
    value: QuantityValue | BalanceValue


class QuantityPublication(Closed):
    analysis_run_id: UUID
    analysis_result_id: UUID
    manifest_id: UUID
    computed_at: datetime
    stale_reasons: list[FreshnessReason | Literal["convention_changed"]]
    value: QuantityValue | BalanceValue


class QuantityRead(Closed):
    id: UUID
    name: str
    spec: ResponseSpec
    job_id: UUID
    state: JobStateName
    failure: ResponseFailureCode | None
    selection: QuantitySelection | None
    published: QuantityPublication | None


class QuantityReading(Closed):
    role: str | None
    time_hours: float | None
    value: float | None
    unit: str | None
    quality: str
    censoring: Censoring | None
    exclusion: str | None
    sample: str | None


class SavedQuantityPlot(QuantityPlotData):
    role: str | None
    unit: str | None


class QuantityReadings(Closed):
    plots: list[SavedQuantityPlot]
    total: int
    readings: list[QuantityReading]
