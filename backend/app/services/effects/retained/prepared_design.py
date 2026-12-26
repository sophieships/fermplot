"""Prepare design units and select Effects terms and factor codings."""

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from app.core.study_levels import FactorCoding, FactorStratum, study_level_label
from app.schemas.analysis_plans import EffectsModel, EffectsModelSuggestion
from app.schemas.prepared_study import PreparedRun, PreparedUnit
from app.schemas.study_effects import EffectsExclusion, EffectsRefusal
from app.services.effects.fit import (
    EffectsDesignShape,
    StudyEffectsDesign,
    StudyUnit,
    effects_coding_defaults,
)
from app.services.prepared_matrix_values import FactorLevel, treatment_level
from app.services.study_summary import cohort_exclusion

type PlannedLevels = tuple[tuple[str, FactorLevel], ...]
type UnitShape = tuple[str | None, str | None, tuple[FactorLevel, ...] | None]


@dataclass(frozen=True, slots=True)
class ActiveFactor:
    """An active factor's identity, current name, version, and declared kind."""

    id: UUID
    name: str
    version: int
    kind: str = "categorical"
    version_id: UUID | None = None
    unit_id: UUID | None = None
    levels: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EffectsDesignUnit:
    """One model unit and the prepared runs it represents."""

    unit_id: str
    name: str
    runs: tuple[PreparedRun, ...]
    block: str | None
    levels: tuple[str, ...]
    declared: bool
    center: bool
    replicate_group: str | None
    whole_plot_label: str | None


@dataclass(frozen=True, slots=True)
class EffectsRunSetting:
    """One prepared run with its planned conditions and replicate declaration."""

    run: PreparedRun
    unit: PreparedUnit
    conditions: PlannedLevels | None

    @property
    def replicate_group(self) -> str | None:
        """Return the named preparation only for a grouped unit."""
        return _replicate_group(self.unit)

    @property
    def replicates_declared(self) -> bool:
        """Accept an independent unit or a grouped unit with a preparation name."""
        return self.replicate_group is not None or self.unit.replicate_kind == "independent"

    @property
    def shape(self) -> UnitShape:
        """Return the block, whole plot and exact levels a preparation must share."""
        return _shape(self.unit, self.conditions)


@dataclass(slots=True)
class PreparedEffectsDesign:
    """The units and factor codings available to the Effects fit."""

    units: list[EffectsDesignUnit] | None = None
    validation: list[EffectsRunSetting] = field(default_factory=list)
    shape: EffectsDesignShape = field(default_factory=EffectsDesignShape)
    default_numeric_factors: frozenset[str] = frozenset()
    numeric_factors: frozenset[str] = frozenset()
    factor_units: dict[str, str | None] = field(default_factory=dict)
    factor_unit_ids: dict[str, UUID | None] = field(default_factory=dict)
    exclusions: Counter[EffectsExclusion] = field(default_factory=Counter)
    refusal: EffectsRefusal | None = None
    split_plot: bool = False


def _exclusion(run: PreparedRun) -> EffectsExclusion | None:
    reason = cohort_exclusion(run)
    if reason is None and run.unit is not None and run.unit.design_role == "validation":
        return "validation"
    return reason


def _levels(unit: PreparedUnit, factors: Sequence[ActiveFactor]) -> PlannedLevels | None:
    planned = {item.factor_id: item for item in unit.conditions if item.kind == "planned"}
    levels = []
    for factor in factors:
        item = planned.get(factor.id)
        if item is None:
            return None
        label = (
            study_level_label(item.value_numeric)
            if item.value_numeric is not None
            else item.value_categorical
        )
        if label is None:
            return None
        levels.append((label, treatment_level(item).level))
    return tuple(levels)


def _replicate_group(unit: PreparedUnit) -> str | None:
    return unit.replicate_group if unit.replicate_kind == "grouped" else None


def _shape(unit: PreparedUnit, levels: PlannedLevels | None) -> UnitShape:
    point = tuple(identity for _, identity in levels) if levels is not None else None
    return unit.block_label, unit.whole_plot_label, point


def prepare_effects_design(
    runs: Sequence[PreparedRun],
    factors: Sequence[ActiveFactor],
    unit_symbols: Mapping[UUID, str],
    model: EffectsModel | None,
    codings: Mapping[UUID, FactorCoding],
    *,
    factor_strata_declared: bool = False,
    planned_units: Sequence[StudyUnit] | None = None,
    unexecuted_units: Sequence[PreparedUnit] = (),
) -> PreparedEffectsDesign:
    """Apply eligibility, replicate grouping and factor coding to the planned design."""
    design = PreparedEffectsDesign()
    members: dict[tuple[str, str], list[tuple[PreparedUnit, PreparedRun | None]]] = {}

    def add(unit: PreparedUnit, run: PreparedRun | None) -> None:
        group = _replicate_group(unit)
        key = ("group", group) if group is not None else ("unit", str(unit.id))
        members.setdefault(key, []).append((unit, run))

    if unexecuted_units:
        design.exclusions["unexecuted"] = len(unexecuted_units)
        for unit in unexecuted_units:
            add(unit, None)
    archived = []
    for run in runs:
        reason = _exclusion(run)
        if reason is not None:
            design.exclusions[reason] += 1
            if reason == "validation" and run.unit is not None:
                design.validation.append(
                    EffectsRunSetting(run, run.unit, _levels(run.unit, factors))
                )
            elif (
                reason == "archived"
                and run.unit is not None
                and run.unit.sample_role in ("treatment", "control")
                and run.unit.design_role != "validation"
            ):
                archived.append(run.unit)
        elif (unit := run.unit) is not None:
            add(unit, run)
    units = []
    factor_units: list[set[UUID | None]] = [set() for _ in factors]
    design.split_plot = (
        factor_strata_declared
        or any(unit.whole_plot_label is not None for unit in archived)
        or any(unit.whole_plot_label is not None for pairs in members.values() for unit, _ in pairs)
    )
    if design.split_plot:
        for unit in archived:
            add(unit, None)
    for (kind, name), pairs in sorted(members.items()):
        conditions = [(_levels(unit, factors), unit) for unit, _ in pairs]
        shapes = {
            (
                unit.block_label,
                unit.whole_plot_label,
                tuple(identity.value for _, identity in levels) if levels is not None else None,
            )
            for levels, unit in conditions
        }
        for levels, _ in conditions:
            if levels is not None:
                for seen, (_, identity) in zip(factor_units, levels, strict=True):
                    seen.add(identity.unit_id)
        if len(shapes) > 1:
            design.refusal = design.refusal or EffectsRefusal(
                reason="replicate_group_inconsistent", replicate_group=name
            )
            continue
        ((block, whole_plot_label, point),) = shapes
        executed = [run for _, run in pairs if run is not None]
        if point is None:
            if design.split_plot:
                design.refusal = design.refusal or EffectsRefusal(
                    reason="split_plot_missing_unit", unit_id=str(pairs[0][0].id)
                )
            if executed:
                design.exclusions["levels_missing"] += len(executed)
            continue
        levels = conditions[0][0]
        assert levels is not None
        unit_id, unit_name = min(
            (str(unit.id), run.name if run is not None else unit.label or str(unit.id))
            for unit, run in pairs
        )
        units.append(
            EffectsDesignUnit(
                unit_id=unit_id,
                name=unit_name,
                runs=tuple(sorted(executed, key=lambda run: run.id)),
                block=block,
                levels=tuple(label for label, _ in levels),
                declared=(
                    kind == "group" or not executed or pairs[0][0].replicate_kind == "independent"
                ),
                center=all(unit.design_role == "center_point" for unit, _ in pairs),
                replicate_group=name if kind == "group" else None,
                whole_plot_label=whole_plot_label,
            )
        )
    if design.refusal is not None:
        return design
    for factor, ids in zip(factors, factor_units, strict=True):
        symbols = [unit_symbols[unit_id] if unit_id is not None else None for unit_id in ids]
        if len(symbols) > 1:
            design.refusal = EffectsRefusal(
                reason="factor_units_differ",
                factors=[factor.name],
                units=sorted(symbols, key=lambda symbol: (symbol is not None, symbol)),
            )
            return design
        if symbols:
            design.factor_units[factor.name] = symbols[0]
            design.factor_unit_ids[factor.name] = next(iter(ids))
    names = tuple(factor.name for factor in factors)
    non_center = [unit.levels for unit in units if not unit.center]
    grid = [{point[i] for point in non_center} for i in range(len(names))]

    def admitted(unit: EffectsDesignUnit, numeric: Collection[str]) -> bool:
        return not unit.center or all(
            name in numeric or level in allowed
            for name, level, allowed in zip(names, unit.levels, grid, strict=True)
        )

    design.shape, design.default_numeric_factors = effects_coding_defaults(
        _model_units(units, names) if planned_units is None else planned_units,
        names,
        {factor.name for factor in factors if factor.kind == "numeric"},
        model,
    )
    numbers = {factor.name for factor in factors if codings.get(factor.id) == "number"}
    categories = {factor.name for factor in factors if codings.get(factor.id) == "categories"}
    design.numeric_factors = (design.default_numeric_factors | numbers) - categories
    design.units = []
    for unit in sorted(units, key=lambda unit: unit.unit_id):
        if design.split_plot or admitted(unit, design.numeric_factors):
            design.units.append(unit)
        elif unit.runs:
            design.exclusions["centre_point_off_grid"] += len(unit.runs)
    undeclared = next((unit for unit in design.units if not unit.declared), None)
    if not factors:
        design.refusal = EffectsRefusal(reason="no_factors")
    elif undeclared is not None:
        design.refusal = EffectsRefusal(
            reason="undeclared_replicates",
            unit_id=undeclared.unit_id,
            unit_name=undeclared.name,
        )
    else:
        for factor, levels in zip(factors, grid, strict=True):
            if codings.get(factor.id) == "number" and len(levels) < 2:
                design.refusal = EffectsRefusal(reason="single_level_factor", factors=[factor.name])
                break
    return design


def unexecuted_cell(
    units: Sequence[EffectsDesignUnit],
    factors: Sequence[ActiveFactor],
    values: Sequence[Sequence[float | None]],
) -> EffectsRefusal | None:
    """Report the first uncovered block, level or setting declared by an unexecuted unit."""
    unexecuted = [unit for unit in units if not unit.runs]
    if not unexecuted:
        return None
    fitted = [
        unit
        for unit, row in zip(units, values, strict=True)
        if any(value is not None for value in row)
    ]
    blocks = {unit.block for unit in fitted}
    points = {unit.levels for unit in fitted}
    levels = [set(column) for column in zip(*(unit.levels for unit in fitted), strict=True)]
    for unit in unexecuted:
        if unit.block not in blocks:
            return EffectsRefusal(reason="empty_cell", levels=[unit.block])
        if unit.levels not in points:
            for factor, level, seen in zip(factors, unit.levels, levels, strict=True):
                if level not in seen:
                    return EffectsRefusal(
                        reason="empty_cell", factors=[factor.name], levels=[level]
                    )
            return EffectsRefusal(
                reason="empty_cell",
                factors=[factor.name for factor in factors],
                levels=list(unit.levels),
            )
    return None


def _model_units(units: Sequence[EffectsDesignUnit], names: Sequence[str]) -> list[StudyUnit]:
    return [
        StudyUnit(
            unit.unit_id,
            unit.block,
            dict(zip(names, unit.levels, strict=True)),
            (),
            unit.declared,
            center=unit.center,
            whole_plot_label=unit.whole_plot_label,
        )
        for unit in units
    ]


def select_effects_model(
    design: PreparedEffectsDesign,
    factors: Sequence[ActiveFactor],
    model: EffectsModel | None,
    factor_strata: Mapping[UUID, FactorStratum] | None = None,
    model_factor_ids: Collection[UUID] = (),
    interaction_factor_ids: Collection[UUID] = (),
) -> StudyEffectsDesign | None:
    """Select a model on the admitted design units."""
    if design.refusal is not None or design.units is None:
        return None
    if (set(model_factor_ids) | set(interaction_factor_ids)) - {factor.id for factor in factors}:
        design.refusal = EffectsRefusal(reason="model_factor_unavailable")
        return None
    names = [factor.name for factor in factors]
    return StudyEffectsDesign(
        _model_units(design.units, names),
        names,
        model,
        numeric_factors=design.numeric_factors,
        shape=design.shape,
        model_factors=[factor.name for factor in factors if factor.id in model_factor_ids],
        interaction_factors=[
            factor.name for factor in factors if factor.id in interaction_factor_ids
        ],
        factor_strata=(
            {
                factor.name: factor_strata[factor.id]
                for factor in factors
                if factor_strata is not None and factor.id in factor_strata
            }
            if design.split_plot
            else None
        ),
    )


def effects_suggestions(
    runs: Sequence[PreparedRun],
    factors: Sequence[ActiveFactor],
    unit_symbols: Mapping[UUID, str],
    model: EffectsModel | None,
    codings: Mapping[UUID, FactorCoding],
    *,
    planned_units: Sequence[StudyUnit],
    model_factor_ids: Collection[UUID],
) -> tuple[EffectsModelSuggestion | None, frozenset[str] | None]:
    """Suggest terms and default factor codings from the design units."""
    design = prepare_effects_design(
        runs, factors, unit_symbols, None, codings, planned_units=planned_units
    )
    selection = (
        select_effects_model(design, factors, None, model_factor_ids=model_factor_ids)
        if design.units is not None and len(design.units) > 0
        else None
    )
    suggestion = (
        None
        if selection is None
        else EffectsModelSuggestion(
            model=selection.suggestion,
            reason="screening_design"
            if selection.suggestion == "main_effects"
            else "supports_full_quadratic"
            if selection.suggestion == "full_quadratic"
            else "supports_two_factor_interactions",
        )
    )
    coding_design = (
        design
        if model is None
        else prepare_effects_design(
            runs, factors, unit_symbols, model, codings, planned_units=planned_units
        )
    )
    defaults = (
        coding_design.default_numeric_factors
        if coding_design.units is not None and len(coding_design.units) > 0
        else None
    )
    return suggestion, defaults
