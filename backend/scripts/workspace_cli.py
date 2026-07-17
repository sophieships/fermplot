"""Workspace resolution shared by database-writing operator scripts."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import Workspace


def resolve_workspace(session: Session, selector: str) -> Workspace:
    """Resolve an explicit workspace UUID or slug and fail closed."""
    try:
        workspace_id = UUID(selector)
    except ValueError:
        workspace_id = None

    query = session.query(Workspace)
    workspace = (
        query.filter(Workspace.id == workspace_id).first()
        if workspace_id is not None
        else query.filter(Workspace.slug == selector).first()
    )
    if workspace is None:
        raise ValueError(f"Workspace {selector!r} was not found")
    return workspace
