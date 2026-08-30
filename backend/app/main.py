"""FastAPI application entrypoint configuring routers and CORS."""

import logging
import math
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.endpoints import (
    access_requests,
    activity,
    analysis,
    audit,
    auth,
    curation,
    data,
    docs,
    experiments,
    ingestion,
    metric_mappings,
    metrics,
    runs,
    samples,
    settings,
    units,
    upload,
    users,
)
from app.core.auth import workspace_enforcement_enabled
from app.core.performance import PerformanceTimingMiddleware, performance_timing_enabled
from app.core.origins import allowed_origins
from app.core.mail import email_backend
from app.core.passwords import warm_password_hasher
from app.core.rate_limit import limiter
from app.db.database import get_db
from app.middleware import (
    AuditContextMiddleware,
    TrustedOriginMiddleware,
)
from app.services.curation_errors import (
    CurationConflictError,
    CurationError,
    CurationNotFoundError,
    RemapMetricError,
)

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Warm slow first uses, and refuse a mail configuration that would fail later.

    Raises:
        RuntimeError: If ``EMAIL_BACKEND`` names no known backend. The first
            send runs as a background task after a 202 has gone out, so a typo
            found there loses the notification with no one watching; here it
            stops the process with the variable named.
    """
    email_backend()
    warm_password_hasher()
    yield


app = FastAPI(title="FermPlot API", version="0.1.0", lifespan=lifespan)


def _custom_rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Handle rate limit exceeded with JSON response and logging."""
    logger.warning(
        "Rate limit exceeded",
        extra={
            "client_ip": getattr(request, "_client_ip", "unknown"),
            "path": request.url.path,
            "limit": exc.detail,
        },
    )
    return JSONResponse(
        status_code=429,
        content={
            "detail": "Rate limit exceeded",
            "limit": exc.detail,
        },
        headers={"Retry-After": "60"},  # Suggest retry after 60 seconds
    )


# Pydantic reports the rejected value back to the sender. For a password that
# means the plaintext leaves the server in an HTTP body and lands wherever
# bodies land — proxy error capture, HAR files, frontend error reporting.
#
# Matched as substrings, not exact names: the request schemas refuse unknown
# keys, so a client that posts `confirm_password` alongside `password` gets a
# 422 that quotes the confirmation field — a value identical to the password.
# `password` and `password_hash` are the only names anywhere in the schema and
# model surface that contain any of these, so nothing legitimate is masked.
SECRET_FIELD_NEEDLES = ("password", "passwd", "pwd", "secret", "credential")


def _is_secret_field(name: object) -> bool:
    """Return whether a request field name looks like it carries a credential."""
    folded = str(name).lower()
    return any(needle in folded for needle in SECRET_FIELD_NEEDLES)


REDACTED = "<redacted>"


def _redacted_input(value: object, *, whole_body: bool) -> object:
    """Return a rejected input with any secret masked.

    A *model*-level validator reports ``loc == ("body",)`` and hands back the
    entire request body, so the field path alone does not say whether a secret is
    in there. Mappings are masked by key. A whole body that arrived as a raw
    string — a form-encoded sign-in post, say — has no key structure to mask and
    can contain anything, so it goes entirely; a string one level down is an
    ordinary field value and is kept, because that is what makes a 422
    actionable.

    A non-finite float becomes its text form. JSON has no literal for infinity
    or NaN, so echoing the number itself would fail serialization and turn the
    422 into a 500 -- the same failure the finiteness rules exist to stop (#649).
    """
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {
            key: (
                REDACTED if _is_secret_field(key) else _redacted_input(item, whole_body=False)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redacted_input(item, whole_body=whole_body) for item in value]
    if whole_body and isinstance(value, (str, bytes)):
        return REDACTED
    return value


def _validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Return FastAPI's validation detail with any secret value removed."""
    errors = []
    for error in exc.errors():
        redacted = dict(error)
        location = tuple(redacted.get("loc", ()))
        if any(_is_secret_field(part) for part in location):
            redacted.pop("input", None)
        elif "input" in redacted:
            redacted["input"] = _redacted_input(
                redacted["input"],
                whole_body=len(location) <= 1,
            )
        errors.append(redacted)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=jsonable_encoder({"detail": errors}),
    )


def _curation_error_handler(request: Request, exc: CurationError) -> JSONResponse:
    """Translate typed curation errors into stable HTTP responses."""
    if isinstance(exc, RemapMetricError):
        return JSONResponse(
            status_code=500,
            content={
                "detail": {
                    "code": f"{exc.action.action_type}_reprocess_failed",
                    "message": str(exc),
                    "curation_action_id": str(exc.action.id),
                    "status": exc.action.status,
                }
            },
        )
    if isinstance(exc, CurationNotFoundError):
        if workspace_enforcement_enabled():
            return JSONResponse(
                status_code=404,
                content={"detail": {"code": "not_found"}},
            )
        status_code = 404
    elif isinstance(exc, CurationConflictError):
        status_code = 409
    else:
        status_code = 422
    return JSONResponse(status_code=status_code, content={"detail": str(exc)})


# Rate limiting
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _custom_rate_limit_handler)
app.add_exception_handler(RequestValidationError, _validation_error_handler)
app.add_exception_handler(CurationError, _curation_error_handler)
if performance_timing_enabled():
    app.add_middleware(PerformanceTimingMiddleware)
app.add_middleware(AuditContextMiddleware)
# Added before CORS so CORS stays outermost: a preflight OPTIONS is answered by
# CORSMiddleware and never reaches this check, and a refused POST still carries
# CORS headers on its 403.
app.add_middleware(TrustedOriginMiddleware)

# CORS for frontend (configurable via env). The same list is the CSRF check's
# trusted set, so both read it through one parser.
cors_origins = allowed_origins()
env = os.getenv("ENV", "production")

if env == "development":
    cors_config = {
        "allow_origins": cors_origins,
        "allow_credentials": True,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
    }
else:
    cors_config = {
        "allow_origins": cors_origins,
        "allow_credentials": True,
        "allow_methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        "allow_headers": [
            "Authorization",
            "Content-Type",
            "X-API-Key",
            "X-Workspace-ID",
        ],
    }

app.add_middleware(CORSMiddleware, **cors_config)

app.include_router(upload.router, prefix="/api", tags=["upload"])
app.include_router(auth.router, prefix="/api", tags=["auth"])
app.include_router(audit.router, prefix="/api", tags=["audit"])
app.include_router(curation.router, prefix="/api", tags=["curation"])
app.include_router(data.router, prefix="/api", tags=["data"])
app.include_router(experiments.router, prefix="/api", tags=["experiments"])
app.include_router(runs.router, prefix="/api", tags=["runs"])
app.include_router(samples.router, prefix="/api", tags=["samples"])
app.include_router(analysis.router, prefix="/api", tags=["analysis"])
app.include_router(docs.router, prefix="/api/docs", tags=["documentation"])
app.include_router(metric_mappings.router, prefix="/api", tags=["metric-mappings"])
app.include_router(metrics.router, prefix="/api", tags=["metrics"])
app.include_router(units.router, prefix="/api", tags=["units"])
app.include_router(settings.router, prefix="/api", tags=["settings"])
app.include_router(ingestion.router, prefix="/api", tags=["ingestion"])
app.include_router(users.router, prefix="/api", tags=["users"])
app.include_router(access_requests.router, prefix="/api", tags=["access-requests"])
app.include_router(activity.router, prefix="/api", tags=["activity"])


@app.get("/")
def read_root():
    """Return basic service status for the API root."""
    return {"message": "FermPlot API is running"}


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    """Return readiness status after verifying database connectivity."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": "disconnected"},
        )

    return {"status": "healthy", "database": "connected"}
