"""Frozen values and contributing runs for saved study indicators."""

from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer

from app.schemas.common import Closed, FiniteFloat, SerializedFields, allow_omitted_response_fields
from app.schemas.prepared_study import SampleRole

KpiStatistic = Literal[
    "run_count",
    "minimum",
    "median",
    "maximum",
    "mean",
    "eligible_count",
    "candidate_count",
    "below_range_count",
    "within_range_count",
    "above_range_count",
]


class KpiContributor(Closed):
    """One eligible run whose retained scalar contributed to the reported value.

    ``run_label``, ``sample_role`` and ``block_label`` are the run's name and planned unit
    as they stood at capture; a null role means the run had no planned unit. A KPI frozen
    before contributors carried them leaves them out, and serializes without them so its
    stored payload hash still holds.
    """

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields("run_label", "sample_role", "block_label")
    )

    run_id: UUID
    run_label: str | None = None
    sample_role: SampleRole | None = None
    block_label: str | None = None
    value: FiniteFloat
    analysis_run_id: UUID
    analysis_result_id: UUID
    input_manifest_id: UUID

    @model_serializer(mode="wrap")
    def _omit_uncaptured(self, handler: SerializerFunctionWrapHandler) -> SerializedFields:
        data: dict[str, object] = handler(self)
        for name in ("run_label", "sample_role", "block_label"):
            if name not in self.model_fields_set:
                del data[name]
        return data


class KpiTreatmentLevel(Closed):
    """The captured level of one factor in a treatment."""

    factor_version_id: UUID
    factor_name: str
    level: str


class KpiTreatment(Closed):
    """A treatment's statistic and the eligible runs that supplied it."""

    levels: list[KpiTreatmentLevel] = Field(min_length=1)
    value: FiniteFloat | None
    eligible_count: int = Field(ge=0)
    run_ids: list[UUID]


class KpiPayload(Closed):
    """One named statistic, its declared scope, denominators and contributing pins."""

    kind: Literal["kpi:v1"]
    schema_version: Literal[1] = 1
    response_id: UUID
    response_label: str
    objective: str
    statistic: KpiStatistic
    block_label: str | None
    all_blocks: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    sample_role: SampleRole | None
    value: FiniteFloat | None
    unit_symbol: str | None
    candidate_count: int = Field(ge=0)
    eligible_count: int = Field(ge=0)
    exclusions: dict[str, int]
    contributors: list[KpiContributor]
    treatments: list[KpiTreatment] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @property
    def has_result(self) -> bool:
        """Report whether the captured scope has a value to display."""
        return self.value is not None or any(row.value is not None for row in self.treatments or ())
