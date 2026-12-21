"""Store and reconstruct analysis plan declarations and their immutable child evidence."""

from sqlalchemy.orm import Session

from app.models.analysis_plans import (
    ExperimentAnalysisPlanEquivalenceTarget,
    ExperimentAnalysisPlanFactorCoding,
    ExperimentAnalysisPlanInteraction,
    ExperimentAnalysisPlanResponseLimit,
    ExperimentAnalysisPlanRevision,
)
from app.models.effects_captures import ExperimentAnalysisPlanEffectsPin
from app.schemas.analysis_plans import (
    AnalysisPlanEquivalenceTarget,
    AnalysisPlanFactorCoding,
    AnalysisPlanFactorStratum,
    AnalysisPlanResponseLimit,
    AnalysisPlanV1,
)
from app.services.analysis_plan_controls import control_preview

_CHILD_FIELDS = {
    "factor_codings",
    "factor_strata",
    "model_factor_ids",
    "interaction_factor_ids",
    "equivalence_targets",
    "response_limits",
}


def analysis_plan_document(row: ExperimentAnalysisPlanRevision) -> AnalysisPlanV1:
    """Assemble the canonical document from the revision and its child rows."""
    return AnalysisPlanV1.model_validate(
        {
            **row.document,
            "model_factor_ids": [
                item.factor_id for item in row.factor_codings if item.model_factor
            ],
            "interaction_factor_ids": (
                [row.interaction.first_factor_id, row.interaction.second_factor_id]
                if row.interaction is not None
                else []
            ),
            "factor_codings": [
                AnalysisPlanFactorCoding(factor_id=item.factor_id, coding=item.coding)
                for item in row.factor_codings
                if item.coding is not None
            ],
            "factor_strata": [
                AnalysisPlanFactorStratum(factor_id=item.factor_id, stratum=item.stratum)
                for item in row.factor_codings
                if item.stratum is not None
            ],
            "equivalence_targets": [
                AnalysisPlanEquivalenceTarget.model_validate(item, from_attributes=True)
                for item in row.equivalence_targets
            ],
            "response_limits": [
                AnalysisPlanResponseLimit.model_validate(item, from_attributes=True)
                for item in row.response_limits
            ],
        }
    )


def stage_revision(
    db: Session,
    row: ExperimentAnalysisPlanRevision,
    document: AnalysisPlanV1,
    targets: list[ExperimentAnalysisPlanEquivalenceTarget] | None = None,
    effects_pins: tuple[ExperimentAnalysisPlanEffectsPin, ...] = (),
    limits: tuple[ExperimentAnalysisPlanResponseLimit, ...] = (),
) -> None:
    """Freeze the post-edit design and seal all child evidence with its revision."""
    db.flush()
    row.document = document.model_dump(mode="json", exclude=_CHILD_FIELDS)
    control = control_preview(db, row.workspace_id, row.experiment_id, {}).before
    row.has_control = control.status != "none"
    factors = {item.factor_id: item for item in control.factors}
    codings = {item.factor_id: item.coding for item in document.factor_codings}
    strata = {item.factor_id: item.stratum for item in document.factor_strata}
    selected = set(document.model_factor_ids)
    declarations = [
        ExperimentAnalysisPlanFactorCoding(
            plan_revision_id=row.id,
            experiment_id=row.experiment_id,
            workspace_id=row.workspace_id,
            factor_id=factor_id,
            coding=codings.get(factor_id),
            control_name=factors[factor_id].factor_name if factor_id in factors else None,
            control_value=factors[factor_id].value if factor_id in factors else None,
            stratum=strata.get(factor_id),
            model_factor=factor_id in selected,
        )
        for factor_id in codings.keys() | strata.keys() | factors.keys() | selected
    ]
    children = [*declarations, *(targets or []), *effects_pins, *limits]
    if document.interaction_factor_ids:
        first, second = document.interaction_factor_ids
        children.append(
            ExperimentAnalysisPlanInteraction(
                plan_revision_id=row.id,
                experiment_id=row.experiment_id,
                workspace_id=row.workspace_id,
                first_factor_id=first,
                second_factor_id=second,
            )
        )
    if children:
        # Inserting the parent seals its child rows against further writes.
        db.add_all(children)
        db.flush()
    db.add(row)
