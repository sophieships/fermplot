from itertools import count
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import SourceProfile

_MAX_NAME = 255


def available_name(db: Session, workspace_id: UUID, stem: str) -> str:
    """Suggest a free profile name, including names reserved by retired profiles."""
    stem = stem.strip()[:_MAX_NAME]
    names = select(SourceProfile.name).where(SourceProfile.workspace_id == workspace_id)
    if db.scalar(names.where(SourceProfile.name == stem)) is None:
        return stem
    taken = set(db.scalars(names))
    numbers = count(2)
    while True:
        suffix = f" {next(numbers)}"
        candidate = stem[: _MAX_NAME - len(suffix)].rstrip() + suffix
        if candidate not in taken:
            return candidate
