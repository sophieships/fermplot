"""Summarize retained scalar values with declared roles, blocks and exact conditions."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from decimal import Decimal, localcontext
from statistics import mean
from typing import cast
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.study_limits import PREPARED_BYTES
from app.models.domain import FactorDefinition
from app.schemas.experiment_design import ConditionKindInput
from app.schemas.prepared_study import (
    PreparedCell,
    PreparedResponse,
    PreparedRun,
    PreparedSelection,
    PreparedStudy,
    PreparedUnit,
)
from app.schemas.retained_balance_results import RetainedBalanceResult, RetainedResponseResult
from app.schemas.retained_inputs import RetainedUnit
from app.schemas.study_summary import (
    BlockSummary,
    CohortExclusion,
    CohortSummary,
    ExclusionReason,
    FactorSummary,
    FactorValueSummary,
    PreparedSummary,
    RangeCounts,
    ResponseSummary,
    RoleStatistics,
    RunStatistics,
    SummaryMember,
    SummaryOptions,
    SummaryPlot,
    SummaryPlotCondition,
    SummaryPlotPoint,
    SummaryRunContext,
)
from app.services.prepared_study import prepare_study
from app.services.scientific_methods import Outcome


def cohort_exclusion(run: PreparedRun) -> CohortExclusion | None:
    """Exclude a run that is not a treatment or control execution of a planned home unit."""
    if run.membership == "reference":
        return "reference"
    if run.archived:
        return "archived"
    if run.unit is None:
        return "unplanned"
    if run.unit.sample_role in ("blank", "unclassified"):
        return run.unit.sample_role
    return None


def summary_exclusion(run: PreparedRun, cell: PreparedCell) -> ExclusionReason | None:
    """Assign one exclusion per candidate, in declared cohort-before-outcome order."""
    cohort = cohort_exclusion(run)
    if cohort is not None:
        return cohort
    if cell.unavailable_reason == "method_not_runnable":
        return "method_not_runnable"
    if cell.freshness != "current":
        return cell.freshness
    if cell.scalar is None:
        return "unavailable"
    if cell.scalar.outcome != Outcome.VALUE:
        return (
            cell.scalar.outcome
            if isinstance(cell.scalar, RetainedBalanceResult)
            else cell.scalar.outcome.value
        )
    return None


def output_unit(study: PreparedStudy, response_id: UUID) -> RetainedUnit | None:
    """Return the output unit of the response's first eligible value, or none without one."""
    return next(
        (
            cell.evidence.output_unit
            for run in study.rows
            for cell in run.cells
            if cell.response_id == response_id
            and cell.evidence is not None
            and summary_exclusion(run, cell) is None
        ),
        None,
    )


def run_statistics(values: list[float]) -> RunStatistics:
    """Summarize one finite retained value per eligible run."""
    ordered = sorted(values)
    count = len(ordered)
    if not count:
        return RunStatistics(run_count=0, minimum=None, median=None, maximum=None, mean=None)
    middle = count // 2
    median = ordered[middle] if count % 2 else mean(ordered[middle - 1 : middle + 1])
    return RunStatistics(
        run_count=count, minimum=ordered[0], median=median, maximum=ordered[-1], mean=mean(ordered)
    )


type _SummaryEntry = tuple[PreparedRun, PreparedCell, float]


def _roles(entries: Sequence[_SummaryEntry]) -> list[RoleStatistics]:
    return [
        RoleStatistics(
            sample_role=role,
            statistics=run_statistics(
                [
                    value
                    for run, _, value in entries
                    if cast(PreparedUnit, run.unit).sample_role == role
                ]
            ),
        )
        for role in ("treatment", "control")
    ]


def range_counts(response: PreparedResponse, values: Sequence[float]) -> RangeCounts | None:
    """Count eligible values against the response's inclusive range."""
    if response.objective != "within_range":
        return None
    low, high = Decimal(cast(str, response.range_low)), Decimal(cast(str, response.range_high))
    levels = [Decimal(str(value)) for value in values]
    return RangeCounts(
        below=sum(value < low for value in levels),
        within=sum(low <= value <= high for value in levels),
        above=sum(value > high for value in levels),
    )


def _factor_summary(
    entries: Sequence[_SummaryEntry],
    options: SummaryOptions,
) -> FactorSummary | None:
    if options.factor_id is None:
        return None
    groups, conditions, missing = defaultdict(list), {}, 0
    for run, cell, value in entries:
        unit = cast(PreparedUnit, run.unit)
        condition = next(
            (
                item
                for item in unit.conditions
                if item.factor_id == options.factor_id and item.kind == options.condition_kind
            ),
            None,
        )
        if condition is None:
            missing += 1
            continue
        numeric = Decimal(condition.value_numeric) if condition.value_numeric is not None else None
        key = (
            unit.block_label,
            condition.factor_version_id,
            numeric,
            condition.value_categorical,
        )
        groups[key].append((run, cell, value))
        conditions[key] = condition
    result = []
    for key in sorted(
        groups,
        key=lambda key: (
            key[0] is None,
            key[0] or "",
            key[1],
            key[2] is None,
            key[2] or 0,
            key[3] or "",
        ),
    ):
        condition = conditions[key]
        result.append(
            FactorValueSummary(
                block_label=key[0],
                factor_version_id=condition.factor_version_id,
                factor_name=condition.factor_name,
                value_numeric=format(key[2], "f") if key[2] is not None else None,
                value_categorical=condition.value_categorical,
                unit_id=condition.unit_id,
                dimensionless=condition.dimensionless,
                statistics=run_statistics([value for _, _, value in groups[key]]),
                roles=_roles(groups[key]),
            )
        )
    return FactorSummary(
        factor_id=options.factor_id,
        condition_kind=cast(ConditionKindInput, options.condition_kind),
        missing_condition_count=missing,
        groups=result,
    )


def _members(
    response: PreparedResponse,
    entries: Sequence[_SummaryEntry],
    selection: PreparedSelection,
) -> list[SummaryMember]:
    ranked = response.objective in ("maximize", "minimize", "target")
    target = Decimal(cast(str, response.target_value)) if response.objective == "target" else None
    scored = []
    # 400 digits cover finite JSON floats and the objective's bounded decimal precision.
    with localcontext() as context:
        context.prec = 400
        for run, cell, value in entries:
            score = abs(Decimal(str(value)) - target) if target is not None else Decimal(str(value))
            order = -score if response.objective == "maximize" else score
            scored.append((order, run, cell, value, score))
    scored.sort(key=lambda item: (item[0], item[1].id) if ranked else (item[1].id,))
    shared = Counter(order for order, *_ in scored)
    members, previous, rank = [], None, 0
    for order, run, cell, value, score in scored:
        if previous is None or order != previous:
            rank += 1
        previous = order
        members.append(
            SummaryMember(
                run_id=run.id,
                value=value,
                analysis_run_id=cast(UUID, cell.analysis_run_id),
                analysis_result_id=cast(UUID, cell.analysis_result_id),
                input_manifest_id=cast(UUID, cell.input_manifest_id),
                rank=rank if ranked else None,
                score=format(score, "f") if ranked else None,
                tied=ranked and shared[order] > 1,
            )
        )
    return members[selection.offset : selection.offset + selection.limit]


def _plot_condition(
    run: PreparedRun,
    factor_id: UUID | None,
    condition_kind: ConditionKindInput | None,
) -> SummaryPlotCondition | None:
    unit = cast(PreparedUnit, run.unit)
    condition = next(
        (
            item
            for item in unit.conditions
            if item.factor_id == factor_id and item.kind == condition_kind
        ),
        None,
    )
    if condition is None:
        return None
    return SummaryPlotCondition(
        factor_version_id=condition.factor_version_id,
        factor_name=condition.factor_name,
        value_numeric=condition.value_numeric,
        value_categorical=condition.value_categorical,
        unit_id=condition.unit_id,
        dimensionless=condition.dimensionless,
    )


def _plot(entries: Sequence[_SummaryEntry], options: SummaryOptions) -> SummaryPlot | None:
    if options.factor_id is None:
        return None
    return SummaryPlot(
        points=[
            SummaryPlotPoint(
                run_id=run.id,
                value=value,
                analysis_run_id=cast(UUID, cell.analysis_run_id),
                analysis_result_id=cast(UUID, cell.analysis_result_id),
                input_manifest_id=cast(UUID, cell.input_manifest_id),
                primary=_plot_condition(run, options.factor_id, options.condition_kind),
                secondary=_plot_condition(run, options.second_factor_id, options.condition_kind),
            )
            for run, cell, value in sorted(entries, key=lambda entry: entry[0].id)
        ]
    )


def _response_summary(
    study: PreparedStudy,
    response: PreparedResponse,
    options: SummaryOptions,
) -> ResponseSummary:
    excluded, entries, blocks = Counter(), [], defaultdict(list)
    block_counts, block_exclusions = Counter(), defaultdict(Counter)
    for run in study.rows:
        cell = next(cell for cell in run.cells if cell.response_id == response.id)
        label = run.unit.block_label if run.unit else None
        block_counts[label] += 1
        reason = summary_exclusion(run, cell)
        if reason is not None:
            excluded[reason] += 1
            block_exclusions[label][reason] += 1
            continue
        scalar = cast(RetainedResponseResult, cell.scalar)
        entry = (run, cell, cast(float, scalar.value))
        entries.append(entry)
        blocks[label].append(entry)
    return ResponseSummary(
        response=response,
        output_unit=output_unit(study, response.id),
        balance_unit=next(
            (
                cell.scalar.basis or cell.scalar.unit
                for _, cell, _ in entries
                if isinstance(cell.scalar, RetainedBalanceResult)
            ),
            None,
        ),
        candidate_count=len(study.rows),
        eligible_count=len(entries),
        exclusions=dict(excluded),
        overall=CohortSummary(
            candidate_count=len(study.rows),
            exclusions=dict(excluded),
            statistics=run_statistics([value for _, _, value in entries]),
            roles=_roles(entries),
            range_counts=range_counts(response, [value for _, _, value in entries]),
        ),
        blocks=[
            BlockSummary(
                block_label=label,
                candidate_count=block_counts[label],
                exclusions=dict(block_exclusions[label]),
                statistics=run_statistics([value for _, _, value in blocks[label]]),
                roles=_roles(blocks[label]),
                range_counts=range_counts(response, [value for _, _, value in blocks[label]]),
            )
            for label in sorted(block_counts, key=lambda label: (label is None, label or ""))
        ],
        factor=_factor_summary(entries, options),
        plot=_plot(entries, options),
        members=_members(response, entries, study.selection),
    )


def summarize_study(study: PreparedStudy, options: SummaryOptions) -> PreparedSummary:
    """Summarize only complete prepared cohorts; page members after all statistics and ranks."""
    if not study.cohort_complete or len(study.rows) != study.totals.runs:
        raise HTTPException(409, detail={"code": "prepared_cohort_incomplete"})
    result = PreparedSummary(
        experiment_id=study.experiment_id,
        experiment_name=study.experiment_name,
        record_revision=study.record_revision,
        context_revision=study.context_revision,
        catalogue_epoch=study.catalogue_epoch,
        active_plan_id=study.active_plan_id,
        active_plan_digest=study.active_plan_digest,
        selection=study.selection,
        options=options,
        totals=study.totals,
        specs=study.specs,
        runs=[
            SummaryRunContext(
                id=run.id,
                name=run.name,
                data_revision=run.data_revision,
                membership=run.membership,
                archived=run.archived,
                reference_label=run.reference_label,
                reference_removed=run.reference_removed_at is not None,
                sample_role=run.unit.sample_role if run.unit else None,
                block_label=run.unit.block_label if run.unit else None,
                replicate_group=run.unit.replicate_group if run.unit else None,
                replicate_kind=run.unit.current_replicate_kind if run.unit else None,
            )
            for run in study.rows
        ],
        responses=[_response_summary(study, response, options) for response in study.responses],
    )
    if len(result.model_dump_json().encode()) > PREPARED_BYTES:
        raise HTTPException(413, detail={"code": "prepared_payload_too_large"})
    return result


def read_study_summary(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
    options: SummaryOptions,
) -> PreparedSummary:
    """Read a complete scoped cohort and exact factor before deriving descriptive summaries."""
    for factor_id in (options.factor_id, options.second_factor_id):
        if factor_id is None:
            continue
        factor = db.scalar(
            select(FactorDefinition.id).where(
                FactorDefinition.id == factor_id,
                FactorDefinition.workspace_id == workspace_id,
                FactorDefinition.experiment_id == experiment_id,
            )
        )
        if factor is None:
            raise workspace_not_found()
    study = prepare_study(db, workspace_id, experiment_id, selection)
    return summarize_study(study, options)
