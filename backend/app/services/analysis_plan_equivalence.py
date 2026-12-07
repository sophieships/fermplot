"""Planned contrasts available for equivalence declarations."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.study_levels import ordered_study_levels, study_level_label
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    ConditionAssignment,
    DesignRole,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    FactorDefinition,
    FactorKind,
)
from app.schemas.analysis_plans import (
    AnalysisPlanV1,
    EquivalenceFactorOption,
    EquivalenceResponseOption,
)
from app.services.study_effects import StudyUnit, effects_coding_defaults


def planned_conditions(
    workspace_id: UUID, experiment_id: UUID
) -> Select[tuple[ConditionAssignment, ExperimentDesignUnit]]:
    """Select current planned assignments of active, non-validation units."""
    item, unit = ConditionAssignment, ExperimentDesignUnit
    return (
        select(item, unit)
        .join(unit, unit.id == item.unit_id)
        .where(
            item.workspace_id == workspace_id,
            item.experiment_id == experiment_id,
            item.kind == "planned",
            item.superseded_at.is_(None),
            unit.retired_at.is_(None),
            unit.design_role != DesignRole.VALIDATION,
        )
    )


def planned_study_units(
    db: Session, workspace_id: UUID, experiment_id: UUID, names: Mapping[UUID, str]
) -> list[StudyUnit]:
    """Load the active planned settings, including units with no run."""
    points: dict[UUID, dict[str, str]] = defaultdict(dict)
    units: dict[UUID, ExperimentDesignUnit] = {}
    for item, unit in db.execute(planned_conditions(workspace_id, experiment_id)):
        if item.factor_id not in names:
            continue
        level = item.value_categorical
        if item.value_numeric is not None:
            level = study_level_label(item.value_numeric)
        assert level is not None
        units[unit.id] = unit
        points[unit.id][names[item.factor_id]] = level
    return [
        StudyUnit(
            str(identity),
            unit.block_label,
            points[identity],
            (),
            True,
            center=unit.design_role == DesignRole.CENTER_POINT,
        )
        for identity, unit in units.items()
    ]


def active_response_options(
    db: Session, workspace_id: UUID, experiment_id: UUID
) -> dict[UUID, EquivalenceResponseOption]:
    """List the response identities, labels, and scales available for plan declarations."""
    response = ExperimentResponseDefinition
    return {
        item.id: EquivalenceResponseOption(id=item.id, label=item.label, scale=item.analysis_scale)
        for item in db.scalars(
            select(response)
            .where(
                response.workspace_id == workspace_id,
                response.experiment_id == experiment_id,
                response.retired_at.is_(None),
            )
            .order_by(response.position, response.id)
        )
    }


def _catalog(
    db: Session, workspace_id: UUID, experiment_id: UUID
) -> tuple[
    Sequence[FactorDefinition],
    dict[UUID, EquivalenceFactorOption],
    dict[UUID, EquivalenceResponseOption],
    list[StudyUnit],
]:
    factor = FactorDefinition
    factors = db.scalars(
        select(factor)
        .where(
            factor.workspace_id == workspace_id,
            factor.experiment_id == experiment_id,
            factor.retired_at.is_(None),
        )
        .order_by(factor.position, factor.id)
    ).all()
    names = {item.id: item.name for item in factors}
    units = planned_study_units(db, workspace_id, experiment_id, names)
    levels: dict[str, set[str]] = defaultdict(set)
    for unit in units:
        if not unit.center:
            for name, level in unit.levels.items():
                levels[name].add(level)
    options = {
        identity: EquivalenceFactorOption(
            id=identity,
            name=name,
            levels=list(ordered_study_levels(levels[name])),
        )
        for identity, name in names.items()
    }
    return factors, options, active_response_options(db, workspace_id, experiment_id), units


def equivalence_options(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
) -> tuple[list[EquivalenceFactorOption], list[EquivalenceResponseOption]]:
    """List planned levels and active responses for authoring."""
    _, factors, responses, _ = _catalog(db, workspace_id, experiment_id)
    return [factor for factor in factors.values() if len(factor.levels) >= 2], list(
        responses.values()
    )


def validate_equivalence_targets(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    document: AnalysisPlanV1,
) -> dict[UUID, EquivalenceResponseOption]:
    """Refuse targets outside the experiment, its planned contrasts, or the response scale."""
    if not document.equivalence_targets:
        return {}
    rows, factors, responses, units = _catalog(db, workspace_id, experiment_id)
    names = [factor.name for factor in factors.values()]
    _, default_numeric = effects_coding_defaults(
        units,
        names,
        {row.name for row in rows if row.kind == FactorKind.NUMERIC},
        document.effects_model,
    )
    codings = {item.factor_id: item.coding for item in document.factor_codings}
    seen = set()
    for target in document.equivalence_targets:
        if target.response_id not in responses or target.factor_id not in factors:
            raise NotVisible()
        response = responses[target.response_id]
        factor = factors[target.factor_id]
        numeric = codings.get(
            target.factor_id, "number" if factor.name in default_numeric else "categories"
        )
        if target.key in seen:
            reason = "declare each directed contrast once"
        elif target.level == target.reference_level:
            reason = "the level and reference level must differ"
        elif target.level not in factor.levels or target.reference_level not in factor.levels:
            reason = "both levels must be planned levels of the factor"
        elif numeric == "number" and len(factor.levels) != 2:
            reason = "a numerically coded factor must have two non-center levels"
        elif response.scale == "raw" and not (
            target.low is not None
            and target.high is not None
            and target.low < 0 < target.high
            and target.ratio_low is None
            and target.ratio_high is None
        ):
            reason = "use only difference bounds with low < 0 < high"
        elif response.scale == "log" and not (
            target.ratio_low is not None
            and target.ratio_high is not None
            and 0 < target.ratio_low < 1 < target.ratio_high
            and target.low is None
            and target.high is None
        ):
            reason = "use only ratio bounds with 0 < low < 1 < high"
        else:
            seen.add(target.key)
            continue
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_equivalence_target_invalid",
            response_id=str(target.response_id),
            factor_id=str(target.factor_id),
            level=target.level,
            reference_level=target.reference_level,
            message=(
                f"{response.label}, {factor.name} ({target.level} vs {target.reference_level}): "
                f"{reason}."
            ),
        )
    return responses
