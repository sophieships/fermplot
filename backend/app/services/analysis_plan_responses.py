"""Response metadata and scope rules shared by analysis plan declarations."""

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import ExperimentResponseDefinition, Unit
from app.schemas.analysis_plans import AnalysisPlanResponseOption, AnalysisPlanV1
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
        # The specification constraint permits an unregistered unit only for inverse-hour rates.
        symbol = case(
            (latest.c.output_unit_id.is_(None) & ~latest.c.output_dimensionless, "1/h"),
            else_=Unit.symbol,
        )
        units = {
            response_id: unit
            for response_id, unit in db.execute(
                select(latest.c.response_id, symbol).outerjoin(
                    Unit, Unit.id == latest.c.output_unit_id
                )
            )
        }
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
