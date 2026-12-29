"""Bounded response definition authoring, spec version projections and job requests."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    MISSING,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    JsonValue,
    StrictBool,
    StringConstraints,
    Tag,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.core.audit_vocabulary import CHANGE_REASON_NOTE_MAX_LENGTH, ChangeReason
from app.core.listing import OffsetPage
from app.core.response_job_status import ResponseFailureCode, ResponseJobState
from app.core.response_objective import ResponseObjective
from app.core.response_quantities import ResponseQuantity
from app.core.study_limits import RESPONSE_DEFINITIONS
from app.schemas.analysis_choice_records import ChoiceRecord
from app.schemas.audit import OptionalChangeReasonPayload
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import CommandReceiptRead, JsonInteger, ResponseModel, Revision
from app.schemas.experiment_design import RetireDesignItem, stored_decimal
from app.schemas.retained_balance_results import BalanceBasis, BalanceUnit
from app.schemas.scientific_specs import (
    BalanceMethod,
    MethodName,
    ScalarMethodName,
    ScientificSpecV1,
)


def _spec_version(value: object) -> str | None:
    if isinstance(value, dict):
        version = value.get("schema_version")
        if "schema_version" not in value and not {"inputs", "species", "gas"} & value.keys():
            version = 1
    else:
        version = getattr(value, "schema_version", None)
    return f"v{version}" if type(version) is int else None


ResponseSpec = Annotated[
    Annotated[ScientificSpecV1, Tag("v1")] | Annotated[ScientificSpecV2, Tag("v2")],
    Discriminator(
        _spec_version,
        custom_error_type="invalid_schema_version",
        custom_error_message="schema_version must be the integer 1 or 2",
    ),
]
RESPONSE_SPEC = TypeAdapter(ResponseSpec)


def run_supplies(role: str) -> bool:
    """Identify inputs that stored response definitions take from the run."""
    return role == "volume"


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
        JsonInteger[Annotated[int, Field(ge=1, le=2147483647, strict=True)]] | MISSING,
        NotAChoice("Orders the response for display."),
    ] = MISSING
    objective: ResponseObjective | MISSING = MISSING
    target_value: str | None = Field(None, min_length=1, max_length=80)
    range_low: str | None = Field(None, min_length=1, max_length=80)
    range_high: str | None = Field(None, min_length=1, max_length=80)
    is_primary: StrictBool | MISSING = MISSING
    analysis_scale: Literal["raw", "log"] | MISSING = MISSING
    quantity: ResponseQuantity | None | MISSING = MISSING
    spec: ResponseSpec | MISSING = MISSING

    _finite = field_validator("target_value", "range_low", "range_high")(_objective_decimal)

    @field_validator("spec", mode="before")
    @classmethod
    def _volume_comes_from_the_run(cls, value: object) -> object:
        if not isinstance(value, dict) or value.get("schema_version") != 2:
            return value
        inputs = value.get("inputs")
        if not isinstance(inputs, dict):
            return value
        for role, given in inputs.items():
            if run_supplies(role):
                raise ValidationError.from_exception_data(
                    cls.__name__,
                    [
                        {
                            "loc": ("inputs", role),
                            "type": PydanticCustomError(
                                "volume_from_run", "The run supplies volume"
                            ),
                            "input": given,
                        }
                    ],
                )
        return value

    @model_validator(mode="after")
    def validate_required_values(self) -> "ResponseUpsert":
        """Require complete new responses and refuse clearing required fields."""
        if self.id is None and any(
            getattr(self, field) is MISSING for field in ("label", "position", "spec")
        ):
            raise ValueError("New responses require label, position and spec")
        return self


def _response_batch_schema(schema: dict[str, JsonValue]) -> None:
    # Same bodies as additionalProperties: false, which makes the conformance generator negate
    # the response item schema, and that negation cannot be canonicalised (#565).
    del schema["additionalProperties"]
    schema["maxProperties"] = 3


@choice_bearing()
class ResponseBatch(OptionalChangeReasonPayload):
    """Atomic batch of response upserts and retirements."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_response_batch_schema)
    responses: list[Annotated[ResponseUpsert, Tag("ResponseUpsert")] | RetireDesignItem] = Field(
        min_length=1, max_length=RESPONSE_DEFINITIONS
    )
    change_reason: Annotated[
        ChangeReason | None,
        NotAChoice("Records audit change reason for modifying or retiring existing responses."),
    ] = None
    change_reason_note: Annotated[
        str | None,
        NotAChoice("Records optional audit change reason note."),
    ] = Field(default=None, min_length=1, max_length=CHANGE_REASON_NOTE_MAX_LENGTH)

    @model_validator(mode="after")
    def _require_change_reason_for_existing_responses(self) -> Self:
        if (
            any(
                isinstance(item, RetireDesignItem) or item.id is not None for item in self.responses
            )
            and self.change_reason is None
        ):
            raise ValueError(
                "change_reason is required when modifying or retiring existing responses"
            )
        return self


class _SpecVersionRead[Spec: ResponseSpec, Method: MethodName, Metric: UUID | None](BaseModel):
    """Immutable effective spec content pinned by jobs and current results."""

    id: UUID
    version: int
    spec: Spec
    choices: list[ChoiceRecord] | None = Field(default=None, exclude_if=lambda v: v is None)
    spec_digest: str
    method: Method
    metric_id: Metric
    output_unit_id: UUID | None
    output_dimensionless: bool
    created_at: datetime


class SpecVersionV1Read(_SpecVersionRead[ScientificSpecV1, ScalarMethodName, UUID]):
    """A scalar definition with one metric and a declared output identity."""


class ResponseSpecMetricRead(BaseModel):
    """One named input metric pinned by a balance definition."""

    input_key: str
    metric_id: UUID


class SpecVersionV2Read(_SpecVersionRead[ScientificSpecV2, BalanceMethod, None]):
    """A balance definition with per-input metric pins and a method-defined output."""

    metric_id: None = None
    inputs: list[ResponseSpecMetricRead]
    output_unit_symbol: BalanceUnit
    output_basis: BalanceBasis | None


type SpecVersionRead = SpecVersionV1Read | SpecVersionV2Read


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
    quantity: ResponseQuantity | None
    retired_at: datetime | None
    active_spec: SpecVersionRead


class ResponseListResponse(OffsetPage):
    """Bounded page of an experiment's responses in display order."""

    paging_after = "responses"
    responses: list[ResponseDefinitionRead]
    cohort_has_gas_sources: bool = False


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

    kind: Literal["response_job_batch", "response_job", "artifact_request"]
    id: UUID
    record_revision: Revision | None = None
    context_revision: Revision | None = None
    control_revision: Revision | None = None


class JobCommandReceiptRead(CommandReceiptRead[JobCommandResultRead]):
    """Uniform reference-only receipt for recompute admission and cancellation."""
