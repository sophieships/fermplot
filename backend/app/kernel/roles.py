"""The workspace role ladder and the one comparison every role decision uses."""

WORKSPACE_ROLES = ("viewer", "technician", "scientist", "admin")


def role_at_least(actual: str | None, minimum: str) -> bool:
    """Return whether ``actual`` reaches ``minimum``; an unknown or missing role reaches nothing.

    Raises:
        ValueError: ``minimum`` is not a workspace role.
    """
    floor = WORKSPACE_ROLES.index(minimum)
    return actual in WORKSPACE_ROLES and WORKSPACE_ROLES.index(actual) >= floor
