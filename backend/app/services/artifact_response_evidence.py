"""Build artifact evidence from prepared response cells."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, TypedDict
from uuid import UUID

from app.core.study_levels import study_level_label
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import ArtifactEdgeKind, ArtifactManifestKind
from app.schemas.artifact_kpi import KpiStatistic, KpiTreatment, KpiTreatmentLevel
from app.schemas.artifacts import KpiSpec
from app.schemas.prepared_study import (
    PreparedCell,
    PreparedResponse,
    PreparedRun,
    PreparedSelection,
    PreparedStudy,
)
from app.schemas.study_summary import RangeCounts, ResponseSummary, RunStatistics
from app.services.prepared_matrix_values import (
    TreatmentLevel,
    current_value,
    selected_conditions,
    treatment_level,
)
from app.services.study_summary import range_counts, run_statistics, summary_exclusion


class ArtifactManifestFields(TypedDict):
    """Manifest fields shared by the artifact kinds."""

    manifest_kind: str
    selection: dict[str, Any]
    catalog_fingerprint: str | None
    catalogue_epoch: int | None
    discovered_series_count: int | None
    original_point_count: int | None
    retained_point_count: int | None
    reduction_algorithm: str | None
    reduction_version: int | None


@dataclass(frozen=True)
class FrozenCell:
    """One response cell as preparation saw it: its result, if any, and why it was stale."""

    response_id: UUID
    run_id: UUID
    analysis_result_id: UUID | None
    reasons: frozenset[str]


def _deciding_responses(selection: PreparedSelection) -> set[UUID]:
    """Name the responses whose values decide which runs the page shows."""
    deciding = {selection.sort_response_id}
    for control in (selection.value_filter, selection.sort):
        if control is not None and control.kind == "response":
            deciding.add(control.response_id)
    return {response_id for response_id in deciding if response_id is not None}


def pinned_cells(
    study: PreparedStudy, cohort: PreparedStudy, response_ids: set[UUID] | None
) -> list[tuple[PreparedRun, PreparedCell]]:
    """Return every cell the evidence depends on: the displayed ones, then the deciding ones.

    A value filter or a response sort reads one response's cell on every candidate run,
    and a run it leaves out today enters the page when that cell gets a value. Those
    cells are pinned for the whole cohort, displayed or not.
    """
    pinned = [
        (row, cell)
        for row in study.rows
        for cell in row.cells
        if response_ids is None or cell.response_id in response_ids
    ]
    seen = {(row.id, cell.response_id) for row, cell in pinned}
    deciding = _deciding_responses(study.selection)
    pinned.extend(
        (row, cell)
        for row in cohort.rows
        for cell in row.cells
        if cell.response_id in deciding and (row.id, cell.response_id) not in seen
    )
    return pinned


def frozen_cells(pinned: list[tuple[PreparedRun, PreparedCell]]) -> list[FrozenCell]:
    """Freeze every pinned cell, computed or empty, with the matrix's own judgement."""
    return [
        FrozenCell(
            response_id=cell.response_id,
            run_id=row.id,
            analysis_result_id=cell.analysis_result_id,
            reasons=frozenset(cell.freshness_reasons),
        )
        for row, cell in pinned
    ]


def response_edges(
    experiment_id: UUID, pinned: list[tuple[PreparedRun, PreparedCell]]
) -> list[dict[str, Any]]:
    """Pin the retained executions behind the selected cells."""
    edges = []
    for row, cell in pinned:
        if (
            cell.analysis_run_id is None
            or cell.analysis_result_id is None
            or cell.run_data_revision is None
            or cell.catalogue_epoch is None
        ):
            continue
        edges.append(
            {
                "edge_kind": ArtifactEdgeKind.RESPONSE_RESULT.value,
                "experiment_id": experiment_id,
                "response_id": cell.response_id,
                "spec_version_id": cell.spec_version_id,
                "analysis_run_id": cell.analysis_run_id,
                "analysis_result_id": cell.analysis_result_id,
                "scientific_input_manifest_id": cell.input_manifest_id,
                "run_id": row.id,
                "data_revision": int(cell.run_data_revision),
                "catalogue_epoch": int(cell.catalogue_epoch),
            }
        )
    return edges


def _uncomputed_cells(cells: list[FrozenCell]) -> list[dict[str, str | list[str]]]:
    """Name every cell that had no result, grouped by response in display order."""
    runs: dict[UUID, list[str]] = {}
    for cell in cells:
        if cell.analysis_result_id is None:
            runs.setdefault(cell.response_id, []).append(str(cell.run_id))
    return [
        {"response_id": str(response_id), "run_ids": run_ids}
        for response_id, run_ids in runs.items()
    ]


def prepared_manifest(study: PreparedStudy, cells: list[FrozenCell]) -> ArtifactManifestFields:
    """Record the resolved study selection and its cells without results."""
    return {
        "manifest_kind": ArtifactManifestKind.PREPARED_STUDY.value,
        "selection": {
            "schema_version": 1,
            "experiment_id": str(study.experiment_id),
            "selection": study.selection.model_dump(mode="json"),
            "resolved_run_ids": [str(run_id) for run_id in study.resolved_run_ids],
            "cohort_complete": study.cohort_complete,
            "uncomputed_cells": _uncomputed_cells(cells),
        },
        "catalog_fingerprint": None,
        "catalogue_epoch": int(study.catalogue_epoch),
        "discovered_series_count": None,
        "original_point_count": None,
        "retained_point_count": None,
        "reduction_algorithm": None,
        "reduction_version": None,
    }


@dataclass(frozen=True)
class KpiScope:
    """The candidates, eligible entries and exclusions one declared KPI scope covers."""

    candidate_count: int
    entries: tuple[tuple[PreparedRun, PreparedCell], ...]
    exclusions: dict[str, int]


def kpi_scope(
    rows: Sequence[PreparedRun],
    response_id: UUID,
    spec: KpiSpec,
    *,
    treatment_run_ids: set[UUID] | None = None,
) -> KpiScope:
    """Return the KPI's candidates, eligible entries and exclusions by block and role."""
    candidates, entries, excluded = 0, [], Counter()
    for row in rows:
        for cell in row.cells:
            if cell.response_id != response_id:
                continue
            block = row.unit.block_label if row.unit is not None else None
            role = row.unit.sample_role if row.unit is not None else None
            if spec.block_label is not None and block != spec.block_label:
                continue
            if spec.sample_role is not None and role != spec.sample_role:
                continue
            candidates += 1
            reason = summary_exclusion(row, cell)
            if reason is None and treatment_run_ids is not None and row.id not in treatment_run_ids:
                excluded["missing_treatment"] += 1
                continue
            if reason is None:
                entries.append((row, cell))
            else:
                excluded[reason] += 1
    return KpiScope(candidates, tuple(entries), dict(sorted(excluded.items())))


_RANGE_FIELDS = {
    "below_range_count": "below",
    "within_range_count": "within",
    "above_range_count": "above",
}


def _scope_count(statistic: KpiStatistic, scope: KpiScope) -> float | None:
    if statistic == "candidate_count":
        return float(scope.candidate_count)
    if statistic == "eligible_count":
        return float(len(scope.entries))
    return None


def _statistic_value(
    statistic: KpiStatistic, statistics: RunStatistics | None, ranges: RangeCounts | None
) -> float | None:
    if statistic in _RANGE_FIELDS:
        if ranges is None:
            raise Refusal(RefusalKind.INVALID, "artifact_kpi_range_unavailable", headers=NO_STORE)
        return float(getattr(ranges, _RANGE_FIELDS[statistic]))
    value = getattr(statistics, statistic) if statistics is not None else None
    return None if value is None else float(value)


def kpi_value(summary: ResponseSummary, spec: KpiSpec, scope: KpiScope) -> float | None:
    """Read the named statistic out of the summary, or count the scope it is declared over.

    Raises:
        Refusal: The declared block is not one this study reports, or
            the named range accounting is unavailable for it.
    """
    if (count := _scope_count(spec.statistic, scope)) is not None:
        return count
    cohort = (
        summary.overall
        if spec.block_label is None
        else next((item for item in summary.blocks if item.block_label == spec.block_label), None)
    )
    if cohort is None:
        raise Refusal(RefusalKind.INVALID, "artifact_kpi_block_not_present", headers=NO_STORE)
    statistics = cohort.statistics
    if spec.sample_role is not None:
        roles = [item for item in cohort.roles if item.sample_role == spec.sample_role]
        statistics = roles[0].statistics if roles else None
    return _statistic_value(spec.statistic, statistics, cohort.range_counts)


def kpi_treatments(
    study: PreparedStudy, response: PreparedResponse, spec: KpiSpec
) -> list[KpiTreatment]:
    """Summarize complete factor assignments in matrix order, across the selected blocks."""
    versions = study.selection.factor_version_ids or ()
    factor_ids = {column.factor_id for column in study.factor_columns}
    groups: dict[tuple[TreatmentLevel, ...], tuple[list[KpiTreatmentLevel], list[PreparedRun]]] = {}
    for row in study.rows:
        conditions = selected_conditions(row, study.selection)
        if not conditions or {item.factor_id for item in conditions.values()} != factor_ids:
            continue
        levels = [conditions[version] for version in versions if version in conditions]
        key = tuple(map(treatment_level, levels))
        if key not in groups:
            groups[key] = (
                [
                    KpiTreatmentLevel(
                        factor_version_id=item.factor_version_id,
                        factor_name=item.factor_name,
                        level=study_level_label(item.value_numeric)
                        if item.value_numeric is not None
                        else item.value_categorical or "",
                    )
                    for item in levels
                ],
                [],
            )
        groups[key][1].append(row)
    result = []
    for levels, rows in groups.values():
        scope = kpi_scope(rows, response.id, spec)
        if scope.candidate_count == 0:
            continue
        count = _scope_count(spec.statistic, scope)
        values = [value for _, cell in scope.entries if (value := current_value(cell)) is not None]
        value = (
            count
            if count is not None
            else _statistic_value(
                spec.statistic, run_statistics(values), range_counts(response, values)
            )
        )
        result.append(
            KpiTreatment(
                levels=levels,
                value=value,
                eligible_count=len(scope.entries),
                run_ids=[row.id for row, _ in scope.entries],
            )
        )
    return result
