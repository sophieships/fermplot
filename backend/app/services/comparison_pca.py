"""Resolve PCA inputs under the comparison snapshot and study freshness rules."""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import get_args
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    MeasurementChannel,
    MeasurementType,
    Unit,
)
from app.schemas.auth import Principal
from app.schemas.comparison_pca import PcaGap, PcaRequest, PcaResponse, PcaVariable
from app.schemas.prepared_study import PreparedSelection
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.run_summaries import RunSummaryAggregation, RunSummaryColumnSelection
from app.services.channel_fetch import CHANNEL_UNIT_SYMBOL
from app.services.comparison_collectors import COMPARISON_CALCULATION_VERSION
from app.services.comparison_treatments import MAX_TREATMENT_READINGS
from app.services.prepared_study import prepare_cohort, read_unit_conditions
from app.services.principal_components import principal_components
from app.services.response_spec_versions import latest_spec_versions
from app.services.run_summaries import summarize_metric_columns
from app.services.series_queries import SeriesScope, resolve_series_scope
from app.services.study_summary import summary_exclusion


@dataclass
class _Inputs:
    options: dict[str, PcaVariable] = field(default_factory=dict)
    values: dict[tuple[str, str], float] = field(default_factory=dict)
    reasons: dict[tuple[str, str], str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)


def _study_inputs(
    db: Session, workspace: UUID, scope: SeriesScope, request: PcaRequest, inputs: _Inputs
) -> None:
    homes: dict[UUID, list[UUID]] = defaultdict(list)
    for run in scope.runs:
        if run.experiment_id:
            homes[run.experiment_id].append(run.id)
    if not homes:
        return
    symbols = {key: symbol for key, symbol in db.execute(select(Unit.id, Unit.symbol))}
    prefixes = {
        key: f"{name} · " if len(homes) > 1 else ""
        for key, name in db.execute(
            select(Experiment.id, Experiment.name).where(
                Experiment.workspace_id == workspace, Experiment.id.in_(homes)
            )
        )
    }
    definition, spec = ExperimentResponseDefinition, ExperimentResponseSpecVersion
    versions = (
        latest_spec_versions()
        .with_only_columns(spec.id, spec.response_id, spec.output_unit_id)
        .where(spec.workspace_id == workspace, spec.experiment_id.in_(homes))
        .subquery()
    )
    selected: dict[UUID, list[UUID]] = defaultdict(list)
    for response, version, unit_id in db.execute(
        select(definition, versions.c.id, versions.c.output_unit_id)
        .join(versions, versions.c.response_id == definition.id)
        .where(
            definition.workspace_id == workspace,
            definition.experiment_id.in_(homes),
            definition.retired_at.is_(None),
        )
        .order_by(definition.experiment_id, definition.position, definition.id)
    ):
        key = f"result:{response.id}"
        inputs.options[key] = PcaVariable(
            label=f"{prefixes[response.experiment_id]}Result · {response.label}",
            unit=symbols.get(unit_id),
        )
        inputs.sources[key] = str(version)
        if key in request.variables:
            selected[response.experiment_id].append(response.id)

    unit = ExperimentDesignUnit
    bindings = db.execute(
        select(unit.id, unit.experiment_id, unit.current_run_id)
        .where(
            unit.workspace_id == workspace,
            unit.current_run_id.in_(request.run_ids),
            unit.retired_at.is_(None),
        )
        .order_by(unit.experiment_id, unit.position)
    ).all()
    assignments = read_unit_conditions(db, workspace, [row.id for row in bindings])
    for binding, experiment, run in bindings:
        run_id = str(run)
        prefix = prefixes[experiment]
        for condition in assignments.get(binding, []):
            if condition.kind not in ("planned", "recorded"):
                continue
            key = f"{condition.kind}:{condition.factor_version_id}"
            numeric = condition.value_numeric
            option = inputs.options.setdefault(
                key,
                PcaVariable(
                    label=f"{prefix}{condition.kind.title()} · {condition.factor_name}",
                    unit=symbols.get(condition.unit_id) if condition.unit_id else None,
                    numeric=numeric is not None,
                    levels={},
                ),
            )
            assert option.levels is not None
            option.levels[run_id] = (
                str(numeric) if numeric is not None else condition.value_categorical or ""
            )
            if numeric is not None:
                inputs.values[run_id, key] = float(numeric)

    # Only selected results need the study's retained-cell freshness and exclusion checks.
    for experiment, responses in selected.items():
        study = prepare_cohort(
            db,
            workspace,
            experiment,
            PreparedSelection(run_ids=homes[experiment], response_ids=responses),
        )
        for row in study.rows:
            run_id = str(row.id)
            for cell in row.cells:
                key = f"result:{cell.response_id}"
                reason = summary_exclusion(row, cell)
                if reason or cell.scalar is None or cell.scalar.value is None:
                    inputs.reasons[run_id, key] = reason or "no result"
                    continue
                inputs.values[run_id, key] = cell.scalar.value
                inputs.sources[f"{run_id}:{key}"] = str(cell.analysis_result_id)
                if isinstance(cell.scalar, RetainedBalanceResult):
                    inputs.options[key] = inputs.options[key].model_copy(
                        update={"unit": cell.scalar.basis or cell.scalar.unit}
                    )
                elif cell.evidence and cell.evidence.output_unit:
                    inputs.options[key] = inputs.options[key].model_copy(
                        update={"unit": cell.evidence.output_unit.symbol}
                    )


def _series_inputs(db: Session, actor: Principal, request: PcaRequest, inputs: _Inputs) -> None:
    channel, metric = MeasurementChannel, MeasurementType
    metrics = db.execute(
        select(
            metric.code,
            metric.name,
            func.sum(channel.point_count),
            func.count(channel.measurement_type_version.distinct()),
            func.min(CHANNEL_UNIT_SYMBOL),
            func.max(CHANNEL_UNIT_SYMBOL),
        )
        .select_from(metric)
        .join(channel, channel.measurement_type_id == metric.id)
        .outerjoin(Unit, Unit.id == channel.unit_id)
        .where(
            channel.workspace_id == active_workspace(actor).id, channel.run_id.in_(request.run_ids)
        )
        .group_by(metric.code, metric.name)
        .order_by(metric.name, metric.code)
    )
    requested = []
    points = 0
    for code, name, count, versions, first, last in metrics:
        selected = False
        for aggregation in get_args(RunSummaryAggregation):
            key = f"{aggregation}:{code}"
            label = "Final" if aggregation == "last" else aggregation.title()
            inputs.options[key] = PcaVariable(
                label=f"{label} · {name}", unit=first if first == last else None
            )
            if key in request.variables:
                if versions > 1:
                    for run in request.run_ids:
                        inputs.reasons[str(run), key] = "different metric versions"
                    continue
                requested.append(RunSummaryColumnSelection(code, aggregation))
                selected = True
        if selected:
            points += count
    if points > MAX_TREATMENT_READINGS:
        raise Refusal(
            RefusalKind.INVALID,
            "pca_reading_limit",
            message=f"Choose fewer runs or series (max {MAX_TREATMENT_READINGS:,} readings).",
        )
    if not requested:
        return
    summaries = summarize_metric_columns(db, actor, request.run_ids, requested)
    for code, aggregation in requested:
        key = f"{aggregation}:{code}"
        units = set()
        for run in request.run_ids:
            run_id = str(run)
            summary = summaries.get((run_id, code))
            if not summary:
                inputs.reasons[run_id, key] = "no series"
                continue
            value = getattr(summary, aggregation)
            if value is None:
                inputs.reasons[run_id, key] = summary.unavailable_reason or "tied final readings"
            else:
                units.add(summary.unit)
                inputs.values[run_id, key] = value
        if len(units) == 1:
            inputs.options[key] = inputs.options[key].model_copy(update={"unit": next(iter(units))})
        elif units:
            for run in request.run_ids:
                if inputs.values.pop((str(run), key), None) is not None:
                    symbol = summaries[str(run), code].unit or "unknown"
                    inputs.reasons[str(run), key] = f"mixed units ({symbol}), use a common unit"


def compare_pca(db: Session, actor: Principal, request: PcaRequest) -> PcaResponse:
    """Discover variables or fit a selection using only server-resolved values."""
    scope = resolve_series_scope(
        db, actor, [str(key) for key in request.run_ids], missing_code="comparison_runs_not_found"
    )
    inputs = _Inputs()
    _study_inputs(db, active_workspace(actor).id, scope, request, inputs)
    _series_inputs(db, actor, request, inputs)
    runs = {str(row.id): row.name for row in scope.runs}
    gaps = []
    for key in request.variables:
        option = inputs.options.get(key)
        for run in runs:
            if (run, key) not in inputs.values:
                reason = "no value for this run" if option else "variable no longer available"
                if option and not option.numeric:
                    reason = "categorical condition, use for color"
                gaps.append(
                    PcaGap(
                        run_id=run,
                        variable=key,
                        reason=inputs.reasons.get((run, key), reason).replace("_", " "),
                    )
                )
    fit, message = principal_components(request, inputs.options, inputs.values, gaps)
    version = f"comparison-{COMPARISON_CALCULATION_VERSION}/pca-2"
    revisions = list(scope.input_revisions)
    fingerprint = canonical_digest(
        {
            "calculation_version": version,
            "request": request.model_dump(mode="json"),
            "input_revisions": [item.model_dump(mode="json") for item in revisions],
            "catalog_fingerprint": scope.catalog_fingerprint,
            "sources": inputs.sources,
            "options": {key: value.model_dump() for key, value in inputs.options.items()},
            "values": sorted((run, key, value) for (run, key), value in inputs.values.items()),
            "gaps": [item.model_dump() for item in gaps],
        },
        ASCII_COMPACT,
    )
    return PcaResponse(
        request=request,
        calculation_version=version,
        input_revisions=revisions,
        catalog_fingerprint=scope.catalog_fingerprint,
        fingerprint=fingerprint,
        runs=runs,
        options=inputs.options,
        gaps=gaps,
        fit=fit,
        message=message,
    )
