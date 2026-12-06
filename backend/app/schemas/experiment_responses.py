"""Bounded response definition authoring, spec version projections and job requests."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.experimental.missing_sentinel import MISSING

from app.core.listing import OffsetPage
from app.core.response_job_status import ResponseFailureCode, ResponseJobState
from app.core.response_objective import ResponseObjective
from app.core.study_limits import RESPONSE_DEFINITIONS
from app.schemas.analysis_choice_records import ChoiceRecord
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import CommandReceiptRead, ResponseModel, Revision
from app.schemas.experiment_design import RetireDesignItem, stored_decimal
from app.schemas.scientific_specs import MethodName, ScientificSpecV1


def _objective_decimal(value: str | None) -> str | None:
    return stored_decimal(value, "Objective values")


class ResponseUpsert(BaseModel):
    """Create a response or patch its definition; a changed spec creates a new version."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: Annotated[UUID | None, NotAChoice("Identifies the response to edit.")] = None
    label: Annotated[str | MISSING, NotAChoice("Names the response.")] = Field(
        MISSING, min_length=1, max_length=120
    )
    position: Annotated[
        Annotated[int, Field(ge=1, le=2147483647, strict=True)] | MISSING,
        NotAChoice("Orders the response for display."),
    ] = MISSING
    objective: ResponseObjective | MISSING = MISSING
    target_value: str | None = Field(None, min_length=1, max_length=80)
    range_low: str | None = Field(None, min_length=1, max_length=80)
    range_high: str | None = Field(None, min_length=1, max_length=80)
    is_primary: StrictBool | MISSING = MISSING
    analysis_scale: Literal["raw", "log"] | MISSING = MISSING
    spec: ScientificSpecV1 | MISSING = MISSING

    _finite = field_validator("target_value", "range_low", "range_high")(_objective_decimal)

    @model_validator(mode="after")
    def validate_required_values(self) -> "ResponseUpsert":
        """Require complete new responses and refuse clearing required fields."""
        if self.id is None and any(
            getattr(self, field) is MISSING for field in ("label", "position", "spec")
        ):
            raise ValueError("New responses require label, position and spec")
        return self


@choice_bearing()
class ResponseBatch(BaseModel):
    """Atomic batch of response upserts and retirements."""

    model_config = ConfigDict(extra="forbid")
    responses: list[ResponseUpsert | RetireDesignItem] = Field(
        min_length=1, max_length=RESPONSE_DEFINITIONS
    )


class SpecVersionRead(BaseModel):
    """Immutable effective spec content pinned by jobs and current results."""

    id: UUID
    version: int
    spec: ScientificSpecV1
    choices: list[ChoiceRecord] | None = Field(default=None, exclude_if=lambda v: v is None)
    spec_digest: str
    method: MethodName
    metric_id: UUID
    output_unit_id: UUID | None
    output_dimensionless: bool
    created_at: datetime


class ResponseDefinitionRead(BaseModel):
    """One response with its active spec version."""

    id: UUID
    label: str
    position: int
    objective: ResponseObjective
    target_value: str | None
    range_low: str | None
    range_high: str | None
    is_primary: bool
    analysis_scale: Literal["raw", "log"]
    retired_at: datetime | None
    active_spec: SpecVersionRead


class ResponseListResponse(OffsetPage):
    """Bounded page of an experiment's responses in display order."""

    paging_after = "responses"
    responses: list[ResponseDefinitionRead]


class RecomputeRequest(BaseModel):
    """Explicit ordered runs and active spec versions to compute, all or nothing."""

    model_config = ConfigDict(extra="forbid")
    run_ids: list[UUID] = Field(min_length=1, max_length=512)
    spec_version_ids: list[UUID] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def validate_unique_selection(self) -> "RecomputeRequest":
        """Refuse repeated identities and more than 6,144 run/version pairs."""
        if len(set(self.run_ids)) != len(self.run_ids):
            raise ValueError("run_ids must be unique")
        if len(set(self.spec_version_ids)) != len(self.spec_version_ids):
            raise ValueError("spec_version_ids must be unique")
        if len(self.run_ids) * len(self.spec_version_ids) > 6144:
            raise ValueError("At most 6144 run/version pairs can be requested together")
        return self


class RefreshRequest(RecomputeRequest):
    """Bounded dependency refresh with explicit resubmission of terminal failures."""

    retry_failed: bool = False


class SystemRefreshRequest(RecomputeRequest):
    """Response pairs and the triggering change that may have made them stale."""

    cause: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ResponseJobResultRead(BaseModel):
    """Immutable execution and result references of a succeeded job."""

    analysis_run_id: UUID
    analysis_result_id: UUID


class ResponseJobRead(BaseModel):
    """Public durable state of one job; no host, backend or path identity."""

    id: UUID
    experiment_id: UUID
    batch_id: UUID
    run_id: UUID
    response_id: UUID
    spec_version_id: UUID
    state: ResponseJobState
    failure_code: ResponseFailureCode | None
    failure_detail: dict[str, JsonValue] | None
    attempt_count: int
    control_revision: Revision
    etag: str
    cancel_requested_at: datetime | None
    created_at: datetime
    finished_at: datetime | None
    result: ResponseJobResultRead | None


class ResponseJobListResponse(OffsetPage):
    """Bounded page of jobs with a complete total for reload rediscovery."""

    paging_after = "jobs"
    jobs: list[ResponseJobRead]


class JobCommandResultRead(ResponseModel):
    """Reference to a batch or job at the original command commit."""

    kind: Literal["response_job_batch", "response_job"]
    id: UUID
    record_revision: Revision | None = None
    context_revision: Revision | None = None
    control_revision: Revision | None = None


class JobCommandReceiptRead(CommandReceiptRead[JobCommandResultRead]):
    """Uniform reference-only receipt for recompute admission and cancellation."""
