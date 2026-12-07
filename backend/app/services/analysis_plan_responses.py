"""Response metadata and scope rules shared by analysis plan declarations."""

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import ExperimentResponseDefinition
from app.schemas.analysis_plans import AnalysisPlanV1, EquivalenceResponseOption


def response_options(
    db: Session, workspace_id: UUID, experiment_id: UUID, *, ids: set[UUID] | None = None
) -> dict[UUID, EquivalenceResponseOption]:
    """List scoped response labels, scales, and retirement status for plan declarations."""
    response = ExperimentResponseDefinition
    query = select(response).where(
        response.workspace_id == workspace_id, response.experiment_id == experiment_id
    )
    if ids is not None:
        query = query.where(response.id.in_(ids))
    return {
        item.id: EquivalenceResponseOption(
            id=item.id,
            label=item.label,
            scale=item.analysis_scale,
            retired=item.retired_at is not None,
        )
        for item in db.scalars(query.order_by(response.position, response.id))
    }


def validate_response_declarations(
    document: AnalysisPlanV1,
    before: AnalysisPlanV1,
    responses: Mapping[UUID, EquivalenceResponseOption],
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
