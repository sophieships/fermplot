"""Read the decision-relevant fields of an experiment matrix without running application code."""

from pathlib import Path
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .draft import (
    Draft,
    Paragraph,
    ReplicateDeclaration,
    Revision,
    RunPin,
    Selection,
    Source,
    read_bytes,
)
from .eligibility import ExclusionReason, NoValue, cohort_reason, summary_reason

COMPARISON_GUIDANCE = (
    "Effects requires planned conditions. Export the planned design or use "
    "Results → Summary → Group by factor → Condition values → Recorded for a recorded summary."
)


class Condition(BaseModel):
    factor_id: UUID
    factor_version_id: UUID
    factor_name: str
    kind: Literal["planned", "recorded"]
    value_numeric: str | None
    value_categorical: str | None
    unit_id: UUID | None
    dimensionless: bool


class Unit(BaseModel):
    id: UUID
    block_label: str | None
    whole_plot_label: str | None = None
    sample_role: Literal["treatment", "control", "blank", "unclassified"]
    design_role: str
    replicate_kind: Literal["grouped", "independent", "unspecified"]
    replicate_group: str | None
    conditions: list[Condition]


class Response(BaseModel):
    id: UUID
    label: str
    spec_version_id: UUID


class _Scalar(BaseModel):
    run_id: UUID
    outcome: Literal["value", NoValue]
    value: FiniteFloat | None = None
    reason: str | None = None
    unit: str | None = None
    basis: str | None = None


class _OutputUnit(BaseModel):
    symbol: str


class _Output(BaseModel):
    dimensionless: bool


class _Evidence(BaseModel):
    output: _Output
    output_unit: _OutputUnit | None


class _Cell(BaseModel):
    response_id: UUID
    spec_version_id: UUID | None = None
    run_data_revision: Revision | None = None
    freshness: Literal["current", "stale", "uncomputed", "unavailable"]
    freshness_reasons: list[str]
    unavailable_reason: str | None = None
    scalar: _Scalar | None = None
    evidence: _Evidence | None = None
    analysis_run_id: UUID | None = None
    analysis_result_id: UUID | None = None
    input_manifest_id: UUID | None = None


class _Row(BaseModel):
    id: UUID
    name: str
    membership: Literal["home"]
    archived: bool
    data_revision: Revision
    unit: Unit | None
    cells: list[_Cell]


class _Page(BaseModel):
    offset: Literal[0]
    limit: int = Field(ge=1, le=200)
    run_ids: None
    reference_run_ids: list[UUID] = Field(max_length=0)
    value_filter: None = None
    condition_kind: Literal["planned", "recorded"] | None = None
    factor_version_ids: list[UUID] | None = None


class _Totals(BaseModel):
    home_runs: int
    runs: int
    references: Literal[0]


class _FactorColumn(BaseModel):
    factor_id: UUID
    factor_version_id: UUID
    kind: Literal["numeric", "categorical"]


class _Matrix(BaseModel):
    factor_columns: list[_FactorColumn] = Field(default_factory=list)
    experiment_id: UUID
    record_revision: Revision
    context_revision: Revision
    catalogue_epoch: Revision
    active_plan_id: UUID | None
    active_plan_digest: str | None
    cohort_complete: Literal[True]
    over_capacity: Literal[False]
    selection: _Page
    totals: _Totals
    resolved_run_ids: list[UUID]
    filtered_runs: int | None = None
    responses: list[Response]
    rows: list[_Row]


class Observation(RunPin):
    run_name: str
    consumed_spec_version_id: UUID | None
    consumed_run_revision: Revision | None
    unit: Unit | None
    value: float | None
    value_unit: str | None
    basis: str | None
    exclusion: ExclusionReason | None
    freshness_reasons: list[str]
    reason: str | None


class Study(BaseModel):
    """One complete, current experiment export with only the fields needed for review."""

    schema_version: Literal[1]
    representation: Literal["experiment_matrix"]
    source: Source
    completion: None = None
    matrix: _Matrix

    @classmethod
    def read(cls, path: str | Path) -> Self:
        return cls.model_validate_json(read_bytes(path, 16 * 1024 * 1024), strict=True)

    @model_validator(mode="after")
    def check_cohort(self) -> Self:
        matrix = self.matrix
        for name in ("experiment_id", "record_revision", "context_revision"):
            if getattr(matrix, name) != getattr(self.source, name):
                raise ValueError(f"Matrix {name} differs from source")
        ids = [row.id for row in matrix.rows]
        if not (
            0 < len(ids) <= matrix.selection.limit
            and len(set(ids)) == len(ids) == matrix.totals.runs == matrix.totals.home_runs
            and sorted(ids) == sorted(matrix.resolved_run_ids)
            and matrix.filtered_runs in (None, len(ids))
        ):
            raise ValueError(
                f"Expected all {matrix.totals.home_runs} home runs exactly once. "
                "Export an unfiltered current study in one page (limit 200)."
            )
        responses = [response.id for response in matrix.responses]
        if not responses or len(set(responses)) != len(responses):
            raise ValueError("Select at least one distinct response")
        for row in matrix.rows:
            if sorted(cell.response_id for cell in row.cells) != sorted(responses):
                raise ValueError(f"Missing or repeated response in run {row.id}")
            for cell in row.cells:
                if cell.scalar and cell.scalar.run_id != row.id:
                    raise ValueError(f"Scalar belongs to another run in {row.id}")
        return self

    def _response(self, response_id: UUID | str) -> Response:
        for response in self.matrix.responses:
            if str(response.id) == str(response_id):
                return response
        raise ValueError(f"Response {response_id} is absent. Choose one listed by fp inspect.")

    def observations(self, response_id: UUID | str) -> list[Observation]:
        """Return one row per home run. Withheld and stale values retain their reasons."""
        response = self._response(response_id)
        observations = []
        for row in self.matrix.rows:
            cell = next(item for item in row.cells if item.response_id == response.id)
            scalar = cell.scalar
            exclusion = summary_reason(
                cohort_reason(
                    reference=False,
                    archived=row.archived,
                    sample_role=row.unit.sample_role if row.unit else None,
                ),
                cell.unavailable_reason,
                cell.freshness,
                scalar.outcome if scalar else None,
            )
            symbol = scalar.unit if scalar else None
            if cell.evidence and cell.evidence.output_unit:
                symbol = cell.evidence.output_unit.symbol
            elif cell.evidence and cell.evidence.output.dimensionless:
                symbol = "1"
            if exclusion is None and (scalar is None or scalar.value is None):
                raise ValueError(f"Run {row.id} has a current value without a number")
            observations.append(
                Observation(
                    declaration=ReplicateDeclaration(
                        kind=row.unit.replicate_kind if row.unit else "unplanned",
                        group=row.unit.replicate_group if row.unit else None,
                    ),
                    run_id=row.id,
                    data_revision=row.data_revision,
                    analysis_run_id=cell.analysis_run_id,
                    analysis_result_id=cell.analysis_result_id,
                    input_manifest_id=cell.input_manifest_id,
                    run_name=row.name,
                    consumed_spec_version_id=cell.spec_version_id,
                    consumed_run_revision=cell.run_data_revision,
                    unit=row.unit,
                    value=scalar.value if scalar and not exclusion else None,
                    value_unit=symbol,
                    basis=scalar.basis if scalar else None,
                    exclusion=exclusion,
                    freshness_reasons=cell.freshness_reasons,
                    reason=scalar.reason if scalar else cell.unavailable_reason,
                )
            )
        return observations

    def compare(
        self,
        response_id: UUID | str,
        *,
        question: str,
        intent: Literal["planned", "exploratory"] = "exploratory",
        narrative: list[Paragraph] | None = None,
    ) -> Draft:
        """Request both native treatment summaries on the same experiment and response."""
        response = self._response(response_id)
        page = self.matrix.selection
        planned = {
            (condition.factor_id, condition.factor_version_id)
            for row in self.matrix.rows
            if row.unit
            for condition in row.unit.conditions
            if condition.kind == "planned"
        }
        if page.condition_kind == "recorded" or not planned:
            raise ValueError(COMPARISON_GUIDANCE)
        if page.condition_kind is None and any(
            not isinstance(item, str) for item in narrative or []
        ):
            raise ValueError("To cite treatments, export again with condition_kind=planned.")
        columns = self.matrix.factor_columns
        versions = [column.factor_version_id for column in columns]
        if page.condition_kind == "planned" or page.factor_version_ids is not None or columns:
            visible = {(column.factor_id, column.factor_version_id) for column in columns}
            if visible != planned or len(set(versions)) != len(versions):
                raise ValueError("Export all planned factor columns to compare treatments.")
            if page.factor_version_ids is not None and page.factor_version_ids != versions:
                raise ValueError("Factor selection differs from the exported column order.")
        selection = Selection(
            source=self.source,
            condition_kind="planned",
            factor_version_ids=(
                versions
                if page.condition_kind == "planned"
                and len({column.factor_id for column in columns}) == len(columns) <= 20
                and all(column.kind == "categorical" for column in columns)
                else []
            ),
            response_id=response.id,
            spec_version_id=response.spec_version_id,
            catalogue_epoch=self.matrix.catalogue_epoch,
            active_plan_id=self.matrix.active_plan_id,
            active_plan_digest=self.matrix.active_plan_digest,
            runs=[
                RunPin.model_validate(row.model_dump(include=set(RunPin.model_fields)))
                for row in self.observations(response.id)
            ],
        )
        return Draft(
            schema_version=1,
            question=question,
            intent=intent,
            selection=selection,
            requests=selection.requests(),
            narrative=narrative or [],
        )
