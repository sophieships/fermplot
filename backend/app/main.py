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
    api_tokens,
    analysis,
    artifact_templates,
    artifacts,
    boards,
    report_publications,
    audit,
    auth,
    curation,
    capabilities,
    catalogue_status,
    data,
    docs,
    experiments,
    experiment_design,
    experiment_duplicate,
    experiment_export,
    experiment_membership,
    experiment_moves,
    experiment_lifecycle,
    experiment_responses,
    experiment_references,
    response_input_discovery,
    report_exports,
    response_preview,
    ingestion,
    metric_mappings,
    metrics,
    runs,
    screening_imports,
    scientific_queries,
    samples,
    settings,
    units,
    upload,
    users,
)
from app.api.refusals import refusal_handler
from app.core.access_log import install_access_log_redaction
from app.core.auth import get_auth_mode
from app.core.capabilities import configured_capabilities
from app.core.delegated_policy import enforce_delegated_policy
from app.core.performance import PerformanceTimingMiddleware, performance_timing_enabled
from app.core.origins import allowed_origins
from app.core.mail import email_backend
from app.core.passwords import warm_password_hasher
from app.core.rate_limit import limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal
from app.kernel.wire import (
    IDEMPOTENCY_KEY_HEADER,
    RECEIPT_ID_HEADER,
    REPLAYED_HEADER,
    WORKSPACE_ID_HEADER,
)
from app.middleware import (
    AuditContextMiddleware,
    DelegatedPolicyMiddleware,
    TrustedOriginMiddleware,
)
from app.services.curation_errors import (
    CurationConflictError,
    CurationError,
    CurationNotFoundError,
    RemapMetricError,
    SynchronousRemapError,
)

logger = logging.getLogger(__name__)
install_access_log_redaction()

@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Warm slow first uses, and refuse an auth or mail configuration that would fail later.

    Raises:
        RuntimeError: If ``AUTH_MODE`` names no known mode, or is ``disabled`` outside
            ``ENV=development``. Every authenticated request would otherwise fail
            while the health check passes.
        RuntimeError: If ``EMAIL_BACKEND`` names no known backend. The first send runs
            as a background task after a 202, where a typo would lose the notification
            silently.
    """
    get_auth_mode()
    configured_capabilities()
    email_backend()
    warm_password_hasher()
    yield


app = FastAPI(
    title="FermPlot API",
    version="0.1.0",
    lifespan=lifespan,
    # scope="function": the guard's exit re-reads the credential and may refuse, and only
    # a function-scoped generator exits before FastAPI sends the response it would refuse.
    dependencies=[Depends(enforce_delegated_policy, scope="function")],
)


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
        headers={"Retry-After": "60"},
    )


# Pydantic echoes the rejected value to the sender, so a password in a 422 body would
# leave the server. Matched as substrings: a client that posts `confirm_password` beside
# `password` gets a 422 quoting the confirmation field, whose value is the password.
SECRET_FIELD_NEEDLES = ("password", "passwd", "pwd", "secret", "credential")


def _is_secret_field(name: object) -> bool:
    """Return whether a request field name looks like it carries a credential."""
    folded = str(name).lower()
    return any(needle in folded for needle in SECRET_FIELD_NEEDLES)


REDACTED = "<redacted>"


def _redacted_input(value: object, *, whole_body: bool) -> object:
    """Return a rejected input with any secret masked.

    A model-level validator reports ``loc == ("body",)`` with the whole body, so
    mappings are masked by key and a whole-body raw string is dropped entirely. A
    non-finite float becomes its text form: JSON has no literal for it, and echoing it
    would turn the 422 into a 500 (#649).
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
    if isinstance(exc, SynchronousRemapError):
        return JSONResponse(status_code=500, content={"detail": {
            "code": "remap_metric_reprocess_failed", "message": str(exc),
            "job_id": str(exc.job_id), "status": "dead_letter",
        }})
    if isinstance(exc, RemapMetricError):
        return JSONResponse(
            status_code=500,
            content={
                "detail": {
                    "code": f"{exc.action_type}_reprocess_failed",
                    "message": str(exc),
                    "curation_action_id": str(exc.action_id),
                    "status": exc.action_status,
                }
            },
        )
    if isinstance(exc, CurationNotFoundError):
        return JSONResponse(
            status_code=404,
            content={"detail": {"code": "not_found"}},
        )
    if isinstance(exc, CurationConflictError):
        status_code = 409
    else:
        status_code = 422
    return JSONResponse(status_code=status_code, content={"detail": str(exc)})


app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _custom_rate_limit_handler)
app.add_exception_handler(RequestValidationError, _validation_error_handler)
app.add_exception_handler(CurationError, _curation_error_handler)
app.add_exception_handler(Refusal, refusal_handler)
# Innermost: it matches the route the router will pick and sees the response it returns.
app.add_middleware(DelegatedPolicyMiddleware)
if performance_timing_enabled():
    app.add_middleware(PerformanceTimingMiddleware)
app.add_middleware(AuditContextMiddleware)
# Added before CORS so CORS stays outermost: the preflight OPTIONS is answered by
# CORSMiddleware, and a refused POST still carries CORS headers on its 403.
app.add_middleware(TrustedOriginMiddleware)

# The same list is the CSRF check's trusted set (app.core.origins).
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
            WORKSPACE_ID_HEADER,
            "If-Match",
            IDEMPOTENCY_KEY_HEADER,
        ],
    }

cors_config["expose_headers"] = [
    "ETag", RECEIPT_ID_HEADER, REPLAYED_HEADER, "Location", "Retry-After"
]
app.add_middleware(CORSMiddleware, **cors_config)

app.include_router(upload.router, prefix="/api", tags=["upload"])
app.include_router(auth.router, prefix="/api", tags=["auth"])
app.include_router(api_tokens.router, prefix="/api", tags=["api-tokens"])
app.include_router(capabilities.router, prefix="/api", tags=["capabilities"])
app.include_router(catalogue_status.router, prefix="/api", tags=["catalogue"])
app.include_router(audit.router, prefix="/api", tags=["audit"])
app.include_router(curation.router, prefix="/api", tags=["curation"])
app.include_router(data.router, prefix="/api", tags=["data"])
app.include_router(experiment_moves.router, prefix="/api", tags=["experiments"])
app.include_router(experiments.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_export.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_duplicate.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_design.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_membership.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_lifecycle.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_responses.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_references.router, prefix="/api", tags=["experiments"])
app.include_router(response_input_discovery.router, prefix="/api", tags=["experiments"])
app.include_router(response_preview.router, prefix="/api", tags=["experiments"])
app.include_router(screening_imports.router, prefix="/api", tags=["screening"])
app.include_router(report_exports.router, prefix="/api", tags=["report-exports"])
app.include_router(runs.router, prefix="/api", tags=["runs"])
app.include_router(scientific_queries.router, prefix="/api", tags=["scientific-queries"])
app.include_router(artifacts.router, prefix="/api", tags=["artifacts"])
app.include_router(boards.router, prefix="/api", tags=["boards"])
app.include_router(artifact_templates.router, prefix="/api", tags=["templates"])
app.include_router(report_publications.router, prefix="/api", tags=["reports"])
app.include_router(samples.router, prefix="/api", tags=["samples"])
app.include_router(analysis.router, prefix="/api", tags=["analysis"])
app.include_router(docs.router, prefix="/api/docs", tags=["documentation"])
app.include_router(metric_mappings.router, prefix="/api", tags=["metric-mappings"])
app.include_router(response_input_discovery.metric_router, prefix="/api", tags=["metrics"])
app.include_router(response_input_discovery.run_router, prefix="/api", tags=["runs"])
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
