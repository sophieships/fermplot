"""Resolve treatment membership from an experiment's current planned design."""

from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Nullable, Row, and_, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.study_levels import study_level_label
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    ConditionAssignment,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentUnitBinding,
    FactorDefinition,
    FactorDefinitionVersion,
    Run,
    Unit,
)
from app.schemas.experiment_design import TreatmentFactorValue, TreatmentKind, TreatmentRead
from app.services.experiment_conditions import current_condition_assignment
from app.services.prepared_matrix_values import TreatmentLevel, treatment_level

type _RunRow = Row[UUID, str, UUID | None, bool, UUID | None, bool]


def _runs(
    db: Session, workspace_id: UUID, experiment_id: UUID, run_ids: Sequence[UUID] | None
) -> Sequence[_RunRow]:
    binding, unit, reference = ExperimentUnitBinding, ExperimentDesignUnit, ExperimentReferenceRun
    latest = (
        select(binding.run_id, binding.unit_id, binding.unbound_at)
        .where(binding.workspace_id == workspace_id, binding.experiment_id == experiment_id)
        .ext(distinct_on(binding.run_id))
        .order_by(binding.run_id, binding.unbound_at.desc().nulls_first(), binding.id.desc())
        .subquery()
    )
    query = (
        select(
            Run.id,
            Run.name,
            Run.experiment_id,
            reference.id.is_not(None),
            Nullable(unit.id),
            unit.retired_at.is_not(None),
        )
        .select_from(Run)
        .outerjoin(latest, latest.c.run_id == Run.id)
        .outerjoin(
            unit,
            and_(
                unit.id == latest.c.unit_id,
                Run.experiment_id == experiment_id,
                or_(latest.c.unbound_at.is_(None), unit.retired_at.is_not(None)),
            ),
        )
        .outerjoin(
            reference,
            and_(
                reference.run_id == Run.id,
                reference.workspace_id == workspace_id,
                reference.experiment_id == experiment_id,
                reference.removed_at.is_(None),
            ),
        )
        .where(Run.workspace_id == workspace_id)
        .order_by(unit.position.nulls_last(), reference.position.nulls_last(), Run.id)
    )
    if run_ids is None:
        return db.execute(
            query.where(or_(Run.experiment_id == experiment_id, reference.id.is_not(None)))
        ).all()
    rows = db.execute(query.where(Run.id.in_(run_ids))).all()
    if len(rows) != len(set(run_ids)):
        raise NotVisible()
    if any(
        home != experiment_id and (home is not None or not is_reference)
        for _, _, home, is_reference, *_ in rows
    ):
        raise Refusal(
            RefusalKind.INVALID,
            "comparison_treatment_experiments",
            message="Each run must have this experiment as its home or be an unhomed reference.",
        )
    return rows


def _planned_values(
    db: Session, workspace_id: UUID, experiment_id: UUID, unit_ids: set[UUID]
) -> tuple[int, dict[UUID, list[TreatmentFactorValue]]]:
    factor, assignment, version = FactorDefinition, ConditionAssignment, FactorDefinitionVersion
    query = (
        select(
            factor.id,
            assignment.unit_id,
            version.id,
            version.name,
            assignment.value_numeric,
            assignment.value_categorical,
            version.unit_id,
            Unit.symbol,
            version.dimensionless,
        )
        .select_from(factor)
        .outerjoin(
            assignment,
            and_(
                assignment.factor_id == factor.id,
                assignment.unit_id.in_(unit_ids),
                assignment.kind == "planned",
                current_condition_assignment(),
            ),
        )
        .outerjoin(version, version.id == assignment.factor_version_id)
        .outerjoin(Unit, Unit.id == version.unit_id)
        .where(
            factor.workspace_id == workspace_id,
            factor.experiment_id == experiment_id,
            factor.retired_at.is_(None),
        )
        .order_by(factor.position, factor.id)
    )
    factor_ids = set()
    values: dict[UUID, list[TreatmentFactorValue]] = defaultdict(list)
    for (
        factor_id,
        unit_id,
        version_id,
        name,
        numeric,
        category,
        measure_id,
        symbol,
        dim,
    ) in db.execute(query):
        factor_ids.add(factor_id)
        if unit_id is not None:
            values[unit_id].append(
                TreatmentFactorValue(
                    factor_id=factor_id,
                    factor_version_id=version_id,
                    factor_name=name,
                    value_numeric=study_level_label(numeric) if numeric is not None else None,
                    value_categorical=category,
                    unit_id=measure_id,
                    unit_symbol=symbol,
                    dimensionless=dim,
                )
            )
    return len(factor_ids), values


def _factor_label(value: TreatmentFactorValue) -> str:
    return " ".join(
        part
        for part in (
            value.factor_name,
            value.value_numeric,
            value.value_categorical,
            value.unit_symbol,
        )
        if part is not None
    )


def resolve_treatments(
    db: Session,
    experiment_id: UUID,
    run_ids: Sequence[UUID] | None = None,
    *,
    workspace_id: UUID,
) -> list[TreatmentRead]:
    """Group all or selected runs of a visible experiment in a single read snapshot.

    Raises:
        NotVisible: A selected run is missing from the workspace.
        Refusal: A selected run is outside the home cohort and unhomed references.
    """
    rows = _runs(db, workspace_id, experiment_id, run_ids)
    factor_count, values_by_unit = _planned_values(
        db,
        workspace_id,
        experiment_id,
        {unit_id for _, _, _, _, unit_id, _ in rows if unit_id is not None},
    )
    groups: dict[UUID | tuple[TreatmentLevel, ...], TreatmentRead] = {}
    for run_id, name, _, is_reference, unit_id, retired in rows:
        values = values_by_unit.get(unit_id, []) if unit_id is not None else []
        kind: TreatmentKind
        if is_reference:
            kind = "reference_run"
        elif retired:
            kind = "retired_unit"
        elif unit_id is None:
            kind = "no_binding"
        elif not values or len(values) != factor_count:
            kind = "incomplete_planned_values"
        else:
            kind = "planned"

        if kind == "planned":
            levels = tuple(treatment_level(value) for value in values)
            key: UUID | tuple[TreatmentLevel, ...] = levels
            identity = {"planned": [level.key() for level in levels]}
            label = " · ".join(map(_factor_label, values))
        else:
            key, identity, label = run_id, {"run_id": run_id}, name
        if key not in groups:
            groups[key] = TreatmentRead(
                id=canonical_digest({"experiment_id": experiment_id, **identity}, ARTIFACT_V1),
                label=label,
                kind=kind,
                factor_values=values,
                run_ids=[],
            )
        groups[key].run_ids.append(run_id)
    return list(groups.values())
