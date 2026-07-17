"""Deterministic development workspaces, personas, and memberships."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class WorkspaceSeed:
    """Stable development workspace definition."""

    id: UUID
    slug: str
    name: str


@dataclass(frozen=True)
class PersonaSeed:
    """Stable development persona definition."""

    id: UUID
    key: str
    email: str
    display_name: str
    memberships: tuple[tuple[UUID, str], ...]
    platform_roles: tuple[str, ...] = ()


DEVELOPMENT_SANDBOX_ID = UUID("00000000-0000-0000-0000-000000000100")
COMPANY_HISTORY_ID = UUID("00000000-0000-0000-0000-000000000101")
LEGACY_QUARANTINE_ID = UUID("00000000-0000-4000-8000-000000000099")

DEVELOPER_USER_ID = UUID("00000000-0000-0000-0000-000000000200")
COMPANY_SCIENTIST_USER_ID = UUID("00000000-0000-0000-0000-000000000201")
WORKSPACE_ADMIN_USER_ID = UUID("00000000-0000-0000-0000-000000000202")

WORKSPACES = (
    WorkspaceSeed(
        id=DEVELOPMENT_SANDBOX_ID,
        slug="development-sandbox",
        name="Development Sandbox",
    ),
    WorkspaceSeed(
        id=COMPANY_HISTORY_ID,
        slug="fictional-company-history",
        name="Fictional Company History",
    ),
)

PERSONAS = (
    PersonaSeed(
        id=DEVELOPER_USER_ID,
        key="developer",
        email="developer@fermplot.local",
        display_name="Developer",
        memberships=((DEVELOPMENT_SANDBOX_ID, "scientist"),),
    ),
    PersonaSeed(
        id=COMPANY_SCIENTIST_USER_ID,
        key="company-scientist",
        email="company-scientist@fermplot.local",
        display_name="Company Scientist",
        memberships=((COMPANY_HISTORY_ID, "scientist"),),
    ),
    PersonaSeed(
        id=WORKSPACE_ADMIN_USER_ID,
        key="workspace-administrator",
        email="workspace-administrator@fermplot.local",
        display_name="Workspace Administrator",
        memberships=(
            (DEVELOPMENT_SANDBOX_ID, "admin"),
            (COMPANY_HISTORY_ID, "admin"),
        ),
        platform_roles=("admin",),
    ),
)

PERSONAS_BY_KEY = {persona.key: persona for persona in PERSONAS}


def membership_id(user_id: UUID, workspace_id: UUID) -> UUID:
    """Return the stable membership ID for a seeded persona and workspace."""
    membership_ids = {
        (DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID): UUID(
            "00000000-0000-0000-0000-000000000300"
        ),
        (COMPANY_SCIENTIST_USER_ID, COMPANY_HISTORY_ID): UUID(
            "00000000-0000-0000-0000-000000000301"
        ),
        (WORKSPACE_ADMIN_USER_ID, DEVELOPMENT_SANDBOX_ID): UUID(
            "00000000-0000-0000-0000-000000000302"
        ),
        (WORKSPACE_ADMIN_USER_ID, COMPANY_HISTORY_ID): UUID(
            "00000000-0000-0000-0000-000000000303"
        ),
    }
    return membership_ids[(user_id, workspace_id)]
