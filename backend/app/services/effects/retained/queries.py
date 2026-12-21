"""Load the design and pinned plan for Effects suggestions."""

from collections.abc import Sequence
from itertools import chain
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.study_limits import PLANNING_LIMITS
from app.models.domain import FactorDefinition, FactorDefinitionVersion, Run, Unit
from app.schemas.analysis_plans import (
    AnalysisPlanV1,
    EffectsFactorCodingSuggestion,
    EffectsModelSuggestion,
)
from app.schemas.prepared_study import PreparedRun, PreparedSelection, PreparedUnit
from app.services.analysis_plan_equivalence import planned_study_units
from app.services.analysis_plans import current_analysis_plan
from app.services.cohort import resolve_cohort
from app.services.effects.retained.prepared_design import ActiveFactor, effects_suggestions
from app.services.experiment_refusals import ExperimentRefused
from app.services.experiments import visible_experiment
from app.services.prepared_study import prepare_design_runs


def active_factors(db: Session, workspace_id: UUID, experiment_id: UUID) -> list[ActiveFactor]:
    """Load the study's active factors and their current versions."""
    latest = (
        select(func.max(FactorDefinitionVersion.version))
        .where(FactorDefinitionVersion.factor_id == FactorDefinition.id)
        .correlate(FactorDefinition)
        .scalar_subquery()
    )
    version = FactorDefinitionVersion
    rows = db.execute(
        select(version)
        .join(FactorDefinition, FactorDefinition.id == version.factor_id)
        .where(
            FactorDefinition.workspace_id == workspace_id,
            FactorDefinition.experiment_id == experiment_id,
            FactorDefinition.retired_at.is_(None),
            version.version == latest,
        )
        .order_by(FactorDefinition.position, FactorDefinition.id)
    ).scalars()
    return [
        ActiveFactor(
            row.factor_id,
            row.name,
            row.version,
            row.kind,
            row.id,
            row.unit_id,
            tuple(row.levels or ()),
        )
        for row in rows
    ]


def planned_unit_symbols(
    db: Session, runs: Sequence[PreparedRun], unexecuted: Sequence[PreparedUnit] = ()
) -> dict[UUID, str]:
    """Resolve unit symbols for the prepared planned conditions."""
    ids = {
        item.unit_id
        for unit in chain((run.unit for run in runs if run.unit is not None), unexecuted)
        for item in unit.conditions
        if item.kind == "planned" and item.unit_id is not None
    }
    if not ids:
        return {}
    return {
        identity: symbol
        for identity, symbol in db.execute(select(Unit.id, Unit.symbol).where(Unit.id.in_(ids)))
    }


def read_effects_suggestions(
    db: Session, workspace_id: UUID, experiment_id: UUID
) -> tuple[EffectsModelSuggestion | None, list[EffectsFactorCodingSuggestion]]:
    """Suggest Effects terms and codings without reading response cells or results."""
    factors = active_factors(db, workspace_id, experiment_id)
    if not factors:
        return None, []
    query, _ = resolve_cohort(db, workspace_id, experiment_id, PreparedSelection())
    limit = PLANNING_LIMITS["home_runs"]
    rows = db.execute(query.order_by(Run.id).limit(limit + 1)).mappings().all()
    model, numeric = None, None
    if len(rows) <= limit:
        revision = current_analysis_plan(db, visible_experiment(db, workspace_id, experiment_id))
        requested = (
            AnalysisPlanV1.model_validate(revision.document).effects_model
            if revision is not None
            else None
        )
        codings = (
            {
                item.factor_id: item.coding
                for item in revision.factor_codings
                if item.coding is not None
            }
            if revision is not None
            else {}
        )
        try:
            runs = prepare_design_runs(db, workspace_id, rows)
        except ExperimentRefused as exc:
            if exc.code != "prepared_payload_too_large":
                raise
            # The revision and its captured evidence remain readable without suggestions.
            return None, []
        planned, _ = planned_study_units(
            db, workspace_id, experiment_id, {factor.id: factor.name for factor in factors}
        )
        model, numeric = effects_suggestions(
            runs,
            factors,
            planned_unit_symbols(db, runs),
            requested,
            codings,
            planned_units=planned,
            model_factor_ids=(
                [item.factor_id for item in revision.factor_codings if item.model_factor]
                if revision is not None
                else []
            ),
        )
    return model, [
        EffectsFactorCodingSuggestion(
            factor_id=factor.id,
            name=factor.name,
            coding=None
            if numeric is None
            else "number"
            if factor.name in numeric
            else "categories",
        )
        for factor in factors
        if factor.kind == "numeric"
    ]
