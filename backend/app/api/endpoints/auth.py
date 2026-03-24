"""Authentication endpoints."""

from fastapi import APIRouter, Depends

from app.core.auth import require_auth
from app.schemas.auth import Principal

router = APIRouter()


@router.get("/auth/me", response_model=Principal)
async def get_current_principal(
    current_principal: Principal = Depends(require_auth),
) -> Principal:
    """Return the resolved principal for the current request."""
    return current_principal
