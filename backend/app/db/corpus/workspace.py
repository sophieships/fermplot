"""Workspace resolution shared by database-writing operator entrypoints."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import Workspace


def resolve_workspace(session: Session, selector: str) -> Workspace:
    """Resolve an explicit workspace UUID or slug and fail closed.

    Args:
        session: An open session; nothing is written.
        selector: A workspace UUID or a workspace slug.

    Returns:
        The matching workspace row.

    Raises:
        ValueError: If no workspace carries that id or slug. Never falls back
            to a default workspace — an operator command must write where it
            was told to or not at all.
    """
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
