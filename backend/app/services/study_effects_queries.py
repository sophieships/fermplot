"""Load the design, scales, and pinned plan for an Effects read."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.study_limits import PLANNING_LIMITS
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.models.domain import (
    ExperimentChange,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    FactorDefinition,
    FactorDefinitionVersion,
    Run,
    Unit,
)
from app.schemas.analysis_choice_records import PersonOrigin
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.analysis_plans import AnalysisPlanV1, EffectsModel, EffectsModelSuggestion
from app.schemas.prepared_study import PreparedRun, PreparedSelection
from app.schemas.study_effects import StudyEffectsRead
from app.services.analysis_plans import current_analysis_plan
from app.services.cohort import resolve_cohort
from app.services.experiments import visible_experiment
from app.services.prepared_study import prepare_design_runs, prepare_study
from app.services.study_effects import Scale
from app.services.study_effects_read import (
    ActiveFactor,
    EffectsPlan,
    EffectsScale,
    effects_model_suggestion,
    study_effects,
)


def _active_factors(db: Session, workspace_id: UUID, experiment_id: UUID) -> list[ActiveFactor]:
    latest = (
        select(func.max(FactorDefinitionVersion.version))
        .where(FactorDefinitionVersion.factor_id == FactorDefinition.id)
        .correlate(FactorDefinition)
        .scalar_subquery()
    )
    rows = db.execute(
        select(FactorDefinition.id, FactorDefinition.name, latest, FactorDefinition.kind)
        .where(
            FactorDefinition.workspace_id == workspace_id,
            FactorDefinition.experiment_id == experiment_id,
            FactorDefinition.retired_at.is_(None),
        )
        .order_by(FactorDefinition.position, FactorDefinition.id)
    ).all()
    return [ActiveFactor(identity, name, version, kind) for identity, name, version, kind in rows]


def _planned_unit_symbols(db: Session, runs: Sequence[PreparedRun]) -> dict[UUID, str]:
    ids = {
        item.unit_id
        for run in runs
        if run.unit is not None
        for item in run.unit.conditions
        if item.kind == "planned" and item.unit_id is not None
    }
    if not ids:
        return {}
    return {
        identity: symbol
        for identity, symbol in db.execute(
            select(Unit.id, Unit.symbol).where(Unit.id.in_(ids))
        ).tuples()
    }


def read_effects_model_suggestion(
    db: Session, workspace_id: UUID, experiment_id: UUID
) -> EffectsModelSuggestion | None:
    """Suggest Effects terms without reading response cells or retained results."""
    factors = _active_factors(db, workspace_id, experiment_id)
    if not factors:
        return None
    query, _ = resolve_cohort(db, workspace_id, experiment_id, PreparedSelection())
    limit = PLANNING_LIMITS["home_runs"]
    rows = db.execute(query.order_by(Run.id).limit(limit + 1)).mappings().all()
    if len(rows) > limit:
        return None
    runs = prepare_design_runs(db, workspace_id, rows)
    return effects_model_suggestion(runs, factors, _planned_unit_symbols(db, runs))


def _model_origin(
    db: Session, revision: ExperimentAnalysisPlanRevision, model: EffectsModel
) -> PersonOrigin:
    row = ExperimentAnalysisPlanRevision
    scope = (row.workspace_id == revision.workspace_id, row.experiment_id == revision.experiment_id)
    previous = (
        select(func.max(row.revision))
        .where(
            *scope,
            row.revision < revision.revision,
            row.document["effects_model"].astext.is_distinct_from(model),
        )
        .scalar_subquery()
    )
    change = db.scalars(
        select(ExperimentChange)
        .join(row, row.change_id == ExperimentChange.id)
        .where(*scope, row.revision > func.coalesce(previous, 0), row.revision <= revision.revision)
        .order_by(row.revision)
        .limit(1)
    ).one()
    assert change.actor_principal_id is not None
    return PersonOrigin(
        kind="person",
        actor=change.actor_name,
        principal_id=change.actor_principal_id,
        time=change.created_at,
        level="experiment",
    )


def read_study_effects(
    db: Session, workspace_id: UUID, experiment_id: UUID, selection: PreparedSelection
) -> StudyEffectsRead:
    """Read a complete study and fit its selected responses, every active one by default."""
    response = ExperimentResponseDefinition
    first_spec = ExperimentResponseSpecVersion
    change = ExperimentChange
    active = db.execute(
        select(
            response.id,
            response.analysis_scale,
            change.actor_name,
            change.actor_principal_id,
            change.created_at,
        )
        .select_from(response)
        .outerjoin(
            first_spec,
            (first_spec.response_id == response.id)
            & (first_spec.version == 1)
            & (response.analysis_scale == Scale.LOG.value),
        )
        .outerjoin(change, change.id == first_spec.change_id)
        .where(
            response.workspace_id == workspace_id,
            response.experiment_id == experiment_id,
            response.retired_at.is_(None),
        )
        .order_by(response.position, response.id)
    ).all()
    scales = {}
    for identity, scale, actor, principal_id, time in active:
        origin = None
        if scale == Scale.LOG:
            assert actor is not None and principal_id is not None and time is not None, (
                "a log-scale response has an authored first spec version"
            )
            origin = PersonOrigin(
                kind="person", actor=actor, principal_id=principal_id, time=time, level="response"
            )
        scales[identity] = EffectsScale(Scale(scale), origin)
    if selection.response_ids is None:
        selection = selection.model_copy(update={"response_ids": list(scales) or None})
    study = prepare_study(db, workspace_id, experiment_id, selection)
    experiment = visible_experiment(db, workspace_id, experiment_id)
    revision = current_analysis_plan(db, experiment)
    plan = None
    if revision is not None:
        pinned = db.execute(
            select(AnalysisConventionVersion).where(
                AnalysisConventionVersion.id == revision.convention_version_id
            )
        ).scalar_one()
        model = AnalysisPlanV1.model_validate(revision.document).effects_model
        plan = EffectsPlan(
            revision.revision,
            pinned.version,
            AnalysisConventionsV1.model_validate(pinned.document),
            model,
            _model_origin(db, revision, model) if model is not None else None,
        )
    return study_effects(
        study,
        _active_factors(db, workspace_id, experiment_id),
        scales,
        plan,
        unit_symbols=_planned_unit_symbols(db, study.rows),
    )
