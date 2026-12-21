"""Response metadata and scope rules shared by analysis plan declarations."""

from collections.abc import Mapping
from typing import Literal, cast, get_args
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.response_objective import ResponseObjective
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import ExperimentDesignUnit, ExperimentResponseDefinition, SampleRole, Unit
from app.schemas.analysis_plans import (
    AnalysisPlanResponseOption,
    AnalysisPlanRevisionRead,
    AnalysisPlanV1,
)
from app.schemas.retained_balance_results import balance_output_identity
from app.schemas.scientific_specs import BalanceMethod
from app.services.response_spec_versions import latest_spec_versions


def response_options(
    db: Session, workspace_id: UUID, experiment_id: UUID, *, ids: set[UUID] | None = None
) -> dict[UUID, AnalysisPlanResponseOption]:
    """List scoped response labels, scales, retirement status, and units for plan reads."""
    response = ExperimentResponseDefinition
    query = select(response).where(
        response.workspace_id == workspace_id, response.experiment_id == experiment_id
    )
    if ids is not None:
        query = query.where(response.id.in_(ids))
    rows = db.scalars(query.order_by(response.position, response.id)).all()
    units = {}
    if ids is None and rows:
        latest = latest_spec_versions([item.id for item in rows]).subquery()
        for response_id, method, symbol in db.execute(
            select(latest.c.response_id, latest.c.method, Unit.symbol).outerjoin(
                Unit, Unit.id == latest.c.output_unit_id
            )
        ):
            if method in get_args(BalanceMethod):
                unit, basis = balance_output_identity(cast(BalanceMethod, method), symbol)
                symbol = basis or unit
            units[response_id] = symbol
    return {
        item.id: AnalysisPlanResponseOption(
            id=item.id,
            label=item.label,
            scale=item.analysis_scale,
            retired=item.retired_at is not None,
            unit_symbol=units.get(item.id),
        )
        for item in rows
    }


def missing_declarations(
    db: Session, workspace_id: UUID, experiment_id: UUID, current: AnalysisPlanRevisionRead | None
) -> list[Literal["primary_question"]]:
    if current is not None and current.document.primary_question is not None:
        return []
    control = select(ExperimentDesignUnit.id).where(
        ExperimentDesignUnit.workspace_id == workspace_id,
        ExperimentDesignUnit.experiment_id == experiment_id,
        ExperimentDesignUnit.retired_at.is_(None),
        ExperimentDesignUnit.sample_role == SampleRole.CONTROL,
    )
    optimizing = select(ExperimentResponseDefinition.id).where(
        ExperimentResponseDefinition.workspace_id == workspace_id,
        ExperimentResponseDefinition.experiment_id == experiment_id,
        ExperimentResponseDefinition.retired_at.is_(None),
        ExperimentResponseDefinition.is_primary.is_(True),
        ExperimentResponseDefinition.objective.in_(
            [ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE]
        ),
    )
    return (
        ["primary_question"]
        if db.scalar(select(control.exists() & optimizing.exists())) is True
        else []
    )


def validate_response_declarations(
    document: AnalysisPlanV1,
    before: AnalysisPlanV1,
    responses: Mapping[UUID, AnalysisPlanResponseOption],
) -> None:
    """Require visible responses and permit only unchanged declarations for retired ones."""
    for field, entries, previous in (
        ("equivalence_targets", document.equivalence_targets, before.equivalence_targets),
        ("response_limits", document.response_limits, before.response_limits),
    ):
        carried = set(previous)
        for index, item in enumerate(entries):
            response = responses.get(item.response_id)
            if response is None:
                raise NotVisible()
            if response.retired:
                if item not in carried:
                    raise Refusal(
                        RefusalKind.INVALID,
                        "analysis_plan_retired_response_declaration",
                        response_id=str(response.id),
                        path=f"/document/{field}/{index}",
                        message=(
                            f"{response.label} is retired. "
                            "Keep or remove its existing declarations."
                        ),
                    )
                carried.remove(item)
