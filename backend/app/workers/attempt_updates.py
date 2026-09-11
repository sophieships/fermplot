"""Write unfinished response and artifact attempts through their ownership tokens."""

from uuid import UUID

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.domain import ArtifactMaterializationAttempt, ResponseJobAttempt


def update_unfinished_attempt(
    db: Session,
    model: type[ResponseJobAttempt] | type[ArtifactMaterializationAttempt],
    attempt_id: UUID,
    token: UUID,
    values: dict,
) -> bool:
    """Update the matching unfinished attempt without committing the caller's transaction."""
    result = db.execute(
        update(model)
        .where(model.id == attempt_id, model.token == token, model.finished_at.is_(None))
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1
