from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.schemas.common import Closed, Digest, FiniteFloat
from app.schemas.data_revision import RunDataRevision
from app.schemas.run_comparison_treatments import MAX_TREATMENT_RUNS


class PcaRequest(Closed):
    run_ids: list[UUID] = Field(min_length=1, max_length=MAX_TREATMENT_RUNS)
    variables: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        default_factory=list, max_length=32
    )
    scaling: Literal["unit_variance", "center"] = "unit_variance"
    missing: Literal["review", "drop_runs", "drop_variables"] = "review"

    @model_validator(mode="after")
    def unique_inputs(self) -> Self:
        if len(set(self.run_ids)) != len(self.run_ids) or len(set(self.variables)) != len(
            self.variables
        ):
            raise ValueError("Select each run and variable only once.")
        return self


class PcaVariable(Closed):
    label: str
    unit: str | None = None
    numeric: bool = True
    levels: dict[str, str] | None = None


class PcaGap(Closed):
    run_id: str
    variable: str
    reason: str


class PcaFit(Closed):
    """Rows follow run_ids, columns follow variables, and component pairs are PC1 then PC2."""

    run_ids: list[str]
    variables: list[str]
    values: list[list[FiniteFloat]]
    means: list[FiniteFloat]
    scales: list[FiniteFloat]
    explained: list[FiniteFloat]
    scores: list[tuple[FiniteFloat, FiniteFloat]]
    loadings: list[tuple[FiniteFloat, FiniteFloat]]
    residual_distances: list[FiniteFloat]
    distance_terms: list[list[FiniteFloat]]
    projected_differences: list[list[FiniteFloat]]


class PcaResponse(Closed):
    request: PcaRequest
    calculation_version: str
    input_revisions: list[RunDataRevision]
    catalog_fingerprint: Digest
    fingerprint: Digest
    runs: dict[str, str]
    options: dict[str, PcaVariable]
    gaps: list[PcaGap]
    message: str | None
    fit: PcaFit | None
