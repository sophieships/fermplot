"""Current authenticated capability discovery without retained permission grants."""

from fastapi import APIRouter, Depends, Request, Response

from app.core.authorization import get_authorization_context
from app.core.capabilities import session_capabilities
from app.core.rate_limit import DATA_LIMIT, limiter
from app.kernel.wire import NO_STORE
from app.schemas.auth import Principal
from app.schemas.capabilities import SessionCapabilities

router = APIRouter()


@router.get("/capabilities", response_model=SessionCapabilities)
@limiter.limit(DATA_LIMIT)
def get_capabilities(
    request: Request,
    response: Response,
    actor: Principal = Depends(get_authorization_context),
) -> SessionCapabilities:
    """Return live effective operations; commands independently recheck their authority."""
    response.headers.update(NO_STORE)
    return session_capabilities(actor)
