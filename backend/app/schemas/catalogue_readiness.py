"""Explicit pilot catalogue approval and independently supplied conversion checks."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from math import isfinite
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, Digest, FiniteNumber, ResponseModel
from app.schemas.scientific_specs import SpecOutput

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
PLAN_SCHEMA_VERSION = 2
_REVIEWED = NotAChoice("Records evidence from the catalogue review.")


class ConversionExpectation(BaseModel):
    """An independently reviewed input and expected canonical output, as decimal text."""

    model_config = ConfigDict(extra="forbid", strict=True)
    source_unit_id: Annotated[UUID, _REVIEWED]
    input_value: Annotated[str, _REVIEWED]
    expected_value: Annotated[str, _REVIEWED]

    @field_validator("input_value", "expected_value")
    @classmethod
    def finite_decimal(cls, value: str) -> str:
        """Reject nonfinite and excessively large fixture literals."""
        if len(value) > 128:
            raise ValueError("Conversion fixture literals must fit in 128 characters")
        try:
            number = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("Conversion fixture literals must be decimal numbers") from exc
        if not number.is_finite():
            raise ValueError("Conversion fixture literals must be finite")
        numeric = float(number)
        if not isfinite(numeric) or (number != 0 and numeric == 0):
            raise ValueError("Conversion fixture literals must be finite binary64-scale decimals")
        return value


class RateUnitPin(ClosedStrict):
    """One reviewed output's exact numerator per one native hour."""

    output_unit_id: UUID
    numerator_unit_id: UUID | None


class RateApproval(ClosedStrict):
    """Explicit fit and basis approval; log approval asserts ratio-scale meaning."""

    fit: Annotated[Literal["linear", "log_linear"], _REVIEWED]
    input_basis: SpecOutput
    output_unit_id: Annotated[UUID, _REVIEWED]
    rationale: Annotated[NonBlank, _REVIEWED]


@choice_bearing()
class PilotMetricApproval(ResponseModel):
    """The approved target and source units for one pinned catalogue metric.

    ``absent_unit`` says whether an observation whose source gave no unit, and which
    adopted this canonical unit as the metric default, is admitted (``adopt_canonical``)
    or stays withheld (``withhold``).
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    metric_id: Annotated[UUID, NotAChoice("Identifies the approved metric.")]
    canonical_unit_id: Annotated[UUID, NotAChoice("Identifies its canonical unit.")]
    absent_unit: Annotated[
        Literal["withhold", "adopt_canonical"], NotAChoice("Authorizes unit eligibility.")
    ]
    source_unit_ids: Annotated[list[UUID], NotAChoice("Identifies reviewed units.")]
    rationale: Annotated[NonBlank, NotAChoice("Records the reviewer's reasoning.")]
    conversions: list[ConversionExpectation] = Field(default_factory=list)
    rate_approvals: list[RateApproval] | None = Field(default=None, exclude_if=lambda v: v is None)
    repeat_limit: FiniteNumber | None = Field(default=None, ge=0, exclude_if=lambda v: v is None)

    def admits_source(self, unit_id: UUID | None) -> bool:
        if unit_id is None:
            return self.absent_unit == "adopt_canonical"
        return unit_id in self.source_unit_ids

    @model_validator(mode="after")
    def consistent_sources(self) -> Self:
        """Require unique sources and conversion checks that name an approved source."""
        if len(self.source_unit_ids) != len(set(self.source_unit_ids)):
            raise ValueError("Source unit identities must be unique")
        if any(check.source_unit_id not in self.source_unit_ids for check in self.conversions):
            raise ValueError("Every conversion check must name an approved source unit")
        return self


def _refuse_dimensionless[Input](data: Input) -> Input:
    if isinstance(data, dict) and "dimensionless" in data:
        raise PydanticCustomError(
            "dimensionless_approval_removed",
            "Approval {metric_id} carries dimensionless={value}; name canonical_unit_id "
            "and absent_unit instead",
            {"metric_id": str(data.get("metric_id")), "value": repr(data["dimensionless"])},
        )
    return data


class PilotCataloguePlan(BaseModel):
    """A human-reviewed metric set bound to the complete inspected catalogue content."""

    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[2]
    expected_catalogue_digest: Digest
    reviewer: NonBlank
    reviewed_at: datetime
    metrics: list[Annotated[PilotMetricApproval, BeforeValidator(_refuse_dimensionless)]] = Field(
        min_length=1
    )
    rate_units: list[RateUnitPin] | None = Field(default=None, exclude_if=lambda v: v is None)

    @field_validator("schema_version", mode="before")
    @classmethod
    def integer_version(cls, value: object) -> int:
        """Reject booleans and coercible strings as schema versions."""
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value

    @model_validator(mode="after")
    def unique_metrics_and_zoned_review(self) -> Self:
        """Require one approval per metric and an unambiguous review instant."""
        if len({metric.metric_id for metric in self.metrics}) != len(self.metrics):
            raise ValueError("Metric identities must be unique")
        outputs = {
            rate.output_unit_id for metric in self.metrics for rate in metric.rate_approvals or ()
        }
        pins = [pin.output_unit_id for pin in self.rate_units or ()]
        if len(pins) != len(set(pins)) or set(pins) != outputs:
            raise ValueError("Rate unit pins must exactly cover distinct approved outputs")
        for metric in self.metrics:
            identities = [
                (
                    rate.fit,
                    rate.input_basis.unit_id,
                    rate.input_basis.dimensionless,
                    rate.output_unit_id,
                )
                for rate in metric.rate_approvals or ()
            ]
            if len(identities) != len(set(identities)):
                raise ValueError("Rate approval tuples must be unique")
        if self.reviewed_at.utcoffset() is None:
            raise ValueError("reviewed_at must include a timezone")
        return self
