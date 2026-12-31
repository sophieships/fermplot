from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from app.schemas.audit import ChangeReasonPayload
from app.schemas.catalogue_readiness import RateApproval
from app.schemas.common import Closed, Digest, Revision
from app.schemas.prepared_study import FreshnessReason, JobStateName
from app.schemas.rate_interval import RateInterval
from app.schemas.response_templates import HarvestTiterTemplate
from app.schemas.retained_inputs import RetainedScalarResult, RetainedWindow
from app.schemas.scientific_specs import IntervalWindow, ScientificSpecV1
from app.schemas.series import AcquisitionRead

QuantityName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class QuantitySeries(Closed):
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
    points: list[tuple[float, float]]
    reading_count: int
    event_tolerance_hours: float


class QuantityInputs(Closed):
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
    spec: ScientificSpecV1
    review: Digest
    selection: QuantitySelection | None = None


class EditQuantity(ChangeReasonPayload, Closed):
    action: Literal["edit"]
    current_job_id: UUID
    name: QuantityName
    spec: ScientificSpecV1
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


class QuantityPreview(Closed):
    data_revision: Revision
    review: Digest
    value: QuantityValue


class QuantityPublication(Closed):
    analysis_run_id: UUID
    analysis_result_id: UUID
    manifest_id: UUID
    computed_at: datetime
    stale_reasons: list[FreshnessReason]
    value: QuantityValue


class QuantityRead(Closed):
    id: UUID
    name: str
    spec: ScientificSpecV1
    job_id: UUID
    state: JobStateName
    failure: str | None
    selection: QuantitySelection | None
    published: QuantityPublication | None
