"""Planned contrasts available for equivalence declarations."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from uuid import UUID

from sqlalchemy import Select, and_, select
from sqlalchemy.orm import Session

from app.core.study_levels import ordered_study_levels, study_level_label
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    ConditionAssignment,
    DesignRole,
    ExperimentDesignUnit,
    FactorDefinition,
    FactorDefinitionVersion,
    FactorKind,
)
from app.schemas.analysis_plans import (
    AnalysisPlanFactorOption,
    AnalysisPlanResponseOption,
    AnalysisPlanV1,
    EquivalenceFactorOption,
)
from app.schemas.prepared_study import PreparedCondition, PreparedUnit
from app.services.effects.fit import StudyUnit, effects_coding_defaults


def planned_conditions(
    workspace_id: UUID, experiment_id: UUID
) -> Select[ConditionAssignment, ExperimentDesignUnit]:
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
) -> tuple[list[StudyUnit], list[PreparedUnit]]:
    """Load coding points and the declarations for units awaiting execution."""
    unit, item, version = ExperimentDesignUnit, ConditionAssignment, FactorDefinitionVersion
    records = db.execute(
        select(unit, item, version)
        .outerjoin(
            item,
            and_(
                item.unit_id == unit.id,
                item.kind == "planned",
                item.superseded_at.is_(None),
                item.factor_id.in_(names),
            ),
        )
        .outerjoin(version, version.id == item.factor_version_id)
        .where(
            unit.workspace_id == workspace_id,
            unit.experiment_id == experiment_id,
            unit.retired_at.is_(None),
            unit.design_role != DesignRole.VALIDATION,
        )
    )
    coding: dict[UUID, ExperimentDesignUnit] = {}
    points: dict[UUID, dict[str, str]] = defaultdict(dict)
    unexecuted: dict[UUID, PreparedUnit] = {}
    for row, assignment, pinned in records:
        if (
            row.current_run_id is None
            and row.sample_role in ("treatment", "control")
            and row.id not in unexecuted
        ):
            unexecuted[row.id] = PreparedUnit(
                id=row.id,
                label=row.label,
                position=row.position,
                sample_role=row.sample_role,
                design_role=DesignRole(row.design_role).value,
                block_label=row.block_label,
                whole_plot_label=row.whole_plot_label,
                replicate_group=row.replicate_group,
                replicate_kind=row.replicate_kind,
                placement=row.placement,
            )
        if assignment is None:
            continue
        numeric = (
            format(assignment.value_numeric, "f") if assignment.value_numeric is not None else None
        )
        level = study_level_label(numeric) if numeric is not None else assignment.value_categorical
        assert level is not None
        points[row.id][names[assignment.factor_id]] = level
        coding[row.id] = row
        if row.id in unexecuted:
            unexecuted[row.id].conditions.append(
                PreparedCondition(
                    id=assignment.id,
                    factor_id=assignment.factor_id,
                    factor_version_id=pinned.id,
                    factor_name=pinned.name,
                    kind="planned",
                    value_numeric=numeric,
                    value_categorical=assignment.value_categorical,
                    unit_id=pinned.unit_id,
                    dimensionless=pinned.dimensionless,
                    provenance=None,
                    reason=None,
                )
            )
    return [
        StudyUnit(
            str(identity),
            row.block_label,
            points[identity],
            (),
            True,
            center=row.design_role == DesignRole.CENTER_POINT,
            whole_plot_label=row.whole_plot_label,
        )
        for identity, row in coding.items()
    ], list(unexecuted.values())


def _catalog(
    db: Session, workspace_id: UUID, experiment_id: UUID
) -> tuple[
    Sequence[FactorDefinition],
    dict[UUID, EquivalenceFactorOption],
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
    units, _ = planned_study_units(db, workspace_id, experiment_id, names)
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
    return factors, options, units


def factor_options(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
) -> tuple[list[AnalysisPlanFactorOption], list[EquivalenceFactorOption]]:
    """List active model factors and the subset with enough levels for a contrast."""
    rows, factors, _ = _catalog(db, workspace_id, experiment_id)
    return (
        [AnalysisPlanFactorOption(id=row.id, name=row.name) for row in rows],
        [factor for factor in factors.values() if len(factor.levels) >= 2],
    )


def validate_equivalence_targets(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    document: AnalysisPlanV1,
    responses: Mapping[UUID, AnalysisPlanResponseOption],
) -> None:
    """Check active response targets against planned contrasts and the response scale."""
    targets = [
        item for item in document.equivalence_targets if not responses[item.response_id].retired
    ]
    if not targets:
        return
    rows, factors, units = _catalog(db, workspace_id, experiment_id)
    names = [factor.name for factor in factors.values()]
    _, default_numeric = effects_coding_defaults(
        units,
        names,
        {row.name for row in rows if row.kind == FactorKind.NUMERIC},
        document.effects_model,
    )
    codings = {item.factor_id: item.coding for item in document.factor_codings}
    seen = set()
    for target in targets:
        if target.factor_id not in factors:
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
