"""Construct the internal principal used for system response jobs."""

from uuid import UUID

from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from app.schemas.auth import Principal, WorkspaceAccess


def system_principal(workspace_id: UUID) -> Principal:
    """Name a workspace for system work whose live authority must still be checked."""
    return Principal(
        id=SYSTEM_PRINCIPAL_ID,
        display_name="system",
        principal_type="service",
        roles=[],
        credential_type="system",
        active_workspace=WorkspaceAccess(id=workspace_id, slug="", name="", role=""),
    )


def is_system_principal(principal: Principal) -> bool:
    """Identify the reserved actor or its credential discriminator."""
    return principal.id == SYSTEM_PRINCIPAL_ID or principal.credential_type == "system"
