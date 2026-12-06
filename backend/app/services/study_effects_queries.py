"""Load the design, scales, and pinned plan for an Effects read."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.domain import (
    ExperimentChange,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    FactorDefinition,
    FactorDefinitionVersion,
)
from app.schemas.analysis_choice_records import PersonOrigin
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects import StudyEffectsRead
from app.services.analysis_plans import current_analysis_plan
from app.services.experiments import visible_experiment
from app.services.prepared_study import prepare_study
from app.services.study_effects import Scale
from app.services.study_effects_read import ActiveFactor, EffectsPlan, EffectsScale, study_effects


def _active_factors(db: Session, workspace_id: UUID, experiment_id: UUID) -> list[ActiveFactor]:
    latest = (
        select(func.max(FactorDefinitionVersion.version))
        .where(FactorDefinitionVersion.factor_id == FactorDefinition.id)
        .correlate(FactorDefinition)
        .scalar_subquery()
    )
    rows = db.execute(
        select(FactorDefinition.id, FactorDefinition.name, latest)
        .where(
            FactorDefinition.workspace_id == workspace_id,
            FactorDefinition.experiment_id == experiment_id,
            FactorDefinition.retired_at.is_(None),
        )
        .order_by(FactorDefinition.position, FactorDefinition.id)
    ).all()
    return [ActiveFactor(identity, name, version) for identity, name, version in rows]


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
        plan = EffectsPlan(
            revision.revision,
            pinned.version,
            AnalysisConventionsV1.model_validate(pinned.document),
        )
    return study_effects(study, _active_factors(db, workspace_id, experiment_id), scales, plan)
