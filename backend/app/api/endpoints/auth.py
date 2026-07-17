"""Authentication endpoints."""

from fastapi import APIRouter, Depends, Request

from app.core.auth import get_principal_context
from app.core.rate_limit import AUTH_LIMIT, limiter
from app.schemas.auth import Principal

router = APIRouter()


@router.get("/auth/me", response_model=Principal)
@limiter.limit(AUTH_LIMIT)
async def get_current_principal(
    request: Request,
    current_principal: Principal = Depends(get_principal_context),
) -> Principal:
    """Return the resolved principal for the current request."""
    return current_principal
