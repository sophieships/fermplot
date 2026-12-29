"""Validate authored model terms and codings against the experiment's planned design."""

from collections.abc import Collection
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    ConditionAssignment,
    DesignRole,
    Experiment,
    FactorDefinition,
    FactorKind,
)
from app.schemas.analysis_plans import AnalysisPlanRevisionInput, AnalysisPlanV1, EffectsModel
from app.services.analysis_plan_equivalence import planned_conditions


def validate_model_factors(
    active: Collection[UUID],
    model: EffectsModel | None,
    selected: Collection[UUID],
    interaction: Collection[UUID],
) -> None:
    """Check model membership before saving or copying the plan."""
    if (set(selected) | set(interaction)) - set(active):
        raise NotVisible()
    if len(set(selected)) != len(selected):
        reason = "Select each model factor once."
    elif interaction and (
        len(interaction) != 2
        or len(set(interaction)) != 2
        or model != "two_factor_interactions"
        or (selected and not set(interaction).issubset(selected))
    ):
        reason = "Choose two distinct model factors for a two-factor interaction."
    else:
        return
    raise Refusal(RefusalKind.INVALID, "analysis_plan_model_factors_invalid", message=reason)


def validate_model_reason(before: AnalysisPlanV1, body: AnalysisPlanRevisionInput) -> None:
    after = body.document
    if (
        (after.model_factor_ids or after.interaction_factor_ids)
        and (
            before.model_factor_ids != after.model_factor_ids
            or before.interaction_factor_ids != after.interaction_factor_ids
            or before.effects_model != after.effects_model
        )
        and not (body.reason or "").strip()
    ):
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_model_reason_required",
            message="Give a reason for selecting these model terms.",
        )


def _number_levels(
    db: Session, experiment: Experiment, ids: set[UUID]
) -> tuple[dict[UUID, set[Decimal]], set[UUID]]:
    levels: dict[UUID, set[Decimal]] = {factor_id: set() for factor_id in ids}
    invalid = set()
    query = planned_conditions(experiment.workspace_id, experiment.id)
    for item, unit in db.execute(query.where(ConditionAssignment.factor_id.in_(ids))):
        try:
            value = Decimal(
                item.value_numeric
                if item.value_numeric is not None
                else item.value_categorical or ""
            )
        except InvalidOperation:
            invalid.add(item.factor_id)
            continue
        if not value.is_finite():
            invalid.add(item.factor_id)
        elif unit.design_role != DesignRole.CENTER_POINT:
            levels[item.factor_id].add(value)
    return levels, invalid


def validate_factor_codings(db: Session, experiment: Experiment, document: AnalysisPlanV1) -> None:
    """Require visible factors and sufficient numeric levels for numeric codings."""
    codings = document.factor_codings
    strata = document.factor_strata
    coding_ids = {item.factor_id for item in codings}
    stratum_ids = {item.factor_id for item in strata}
    ids = (
        coding_ids
        | stratum_ids
        | set(document.model_factor_ids)
        | set(document.interaction_factor_ids)
    )
    if not ids:
        return
    factors = {
        row.id: row
        for row in db.scalars(
            select(FactorDefinition).where(
                FactorDefinition.id.in_(ids),
                FactorDefinition.workspace_id == experiment.workspace_id,
                FactorDefinition.experiment_id == experiment.id,
            )
        )
    }
    if ids - factors.keys():
        raise NotVisible()
    validate_model_factors(
        {item.id for item in factors.values() if item.retired_at is None},
        document.effects_model,
        document.model_factor_ids,
        document.interaction_factor_ids,
    )
    if len(stratum_ids) != len(strata):
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_duplicate_factor_stratum",
            message="Set each factor's stratum once.",
        )
    if len(coding_ids) != len(codings):
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_duplicate_factor_coding",
            message="Set each factor's coding once.",
        )
    numbers = [factors[item.factor_id] for item in codings if item.coding == "number"]
    if not numbers:
        return
    levels, invalid = _number_levels(db, experiment, {factor.id for factor in numbers})
    for factor in numbers:
        if factor.kind != FactorKind.NUMERIC:
            reason = "the factor must be declared numeric"
        elif factor.id in invalid:
            reason = "all planned levels must be finite decimals"
        elif len(levels[factor.id]) < 2:
            reason = "the design needs at least two distinct non-centre levels"
        else:
            continue
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_number_coding_invalid",
            factor_id=str(factor.id),
            message=f"{factor.name}: {reason}.",
        )
