"""Authenticated reads of the global balance method options."""

from fastapi import APIRouter, Depends, Request

from app.core.auth import require_auth
from app.core.rate_limit import DATA_LIMIT, limiter
from app.schemas.balance_method_options import BalanceMethodsRead, balance_method_options

router = APIRouter()


@router.get(
    "/balance-methods",
    response_model=BalanceMethodsRead,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def list_balance_methods(request: Request) -> BalanceMethodsRead:
    """Return the methods and inputs available when authoring a balance response."""
    return balance_method_options()
