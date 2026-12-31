from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import StringConstraints

from app.core.response_job_status import ResponseFailureCode
from app.schemas.audit import ChangeReasonPayload
from app.schemas.common import Closed, Digest, Revision
from app.schemas.prepared_study import FreshnessReason, JobStateName
from app.schemas.rate_interval import RateInterval
from app.schemas.retained_inputs import RetainedScalarResult, RetainedWindow
from app.schemas.scientific_specs import ScientificSpecV1

QuantityName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class DeclareQuantity(Closed):
    action: Literal["declare"]
    name: QuantityName
    spec: ScientificSpecV1
    review: Digest


class EditQuantity(ChangeReasonPayload, Closed):
    action: Literal["edit"]
    current_job_id: UUID
    name: QuantityName
    spec: ScientificSpecV1
    review: Digest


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
    failure: ResponseFailureCode | None
    published: QuantityPublication | None
