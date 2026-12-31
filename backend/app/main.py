import logging
import math
import os
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import iter_route_contexts
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp

from app.api.command_routes import declare_idempotency_keys, declare_shared_refusals
from app.api.endpoints import (
    access_requests,
    activity,
    analysis,
    analysis_choices,
    analysis_conventions,
    api_tokens,
    artifact_requests,
    artifact_templates,
    artifacts,
    assay_reader_keys,
    audit,
    auth,
    auth_recovery,
    balance_methods,
    boards,
    browser_errors,
    capabilities,
    catalogue_status,
    channel_rules,
    clock_alignment,
    curation,
    data,
    docs,
    event_import,
    experiment_analysis_plans,
    experiment_design,
    experiment_duplicate,
    experiment_effects,
    experiment_export,
    experiment_lifecycle,
    experiment_membership,
    experiment_moves,
    experiment_planner,
    experiment_references,
    experiment_response_history,
    experiment_responses,
    experiments,
    growth_suggestion,
    ingestion,
    metric_mappings,
    metric_reads,
    metrics,
    notes,
    oidc,
    organisms,
    profile_library,
    reference_sets,
    report_publications,
    response_input_discovery,
    response_preview,
    run_calibrations,
    run_export,
    run_facts,
    run_gas,
    run_opening_amounts,
    run_pca,
    run_setups,
    run_solutions,
    run_volumes,
    runs,
    samples,
    scientific_queries,
    seed_links,
    settings,
    source_changes,
    source_file_batches,
    source_file_preview,
    source_file_split,
    source_file_station,
    source_files,
    source_profiles,
    species,
    units,
    upload,
    users,
    vessels,
    workspace_export,
)
from app.api.nul_characters import refuse_nul_characters
from app.api.refusals import (
    BODY_PARSE_ERROR,
    UNPROCESSABLE,
    declare_bodies,
    refusal_handler,
    refusal_response,
)
from app.auth import configured_capabilities, enforce_delegated_policy
from app.core.access_log import install_access_log_redaction
from app.core.auth_config import AuthMode, get_auth_mode, privacy_notice_url
from app.core.mail import email_backend
from app.core.oidc import provider
from app.core.origins import allowed_origins, development_hosts
from app.core.passwords import warm_password_hasher
from app.core.performance import PerformanceTimingMiddleware, performance_timing_enabled
from app.core.rate_limit import limiter
from app.core.tokens import validate_token_config
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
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
from app.services.audit_context import is_audit_strict

logger = logging.getLogger(__name__)
install_access_log_redaction()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    """Warm slow first uses and fail startup on invalid auth, audit, or mail configuration.

    Raises:
        RuntimeError: If ``AUTH_MODE`` is unknown or ``disabled`` outside
            ``ENV=development``, ``AUDIT_STRICT`` is false outside ``ENV=development``,
            ``EMAIL_BACKEND`` is unknown (background sends after 202
            would fail silently), or ``PRIVACY_NOTICE_URL`` is not an absolute http(s) URL.
    """
    if get_auth_mode() == AuthMode.JWT:
        validate_token_config()
    is_audit_strict()
    privacy_notice_url()
    provider()
    configured_capabilities()
    email_backend()
    warm_password_hasher()
    yield


class _AuditedAPI(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        """Keep the audit context active for Starlette's unhandled error response."""
        return AuditContextMiddleware(super().build_middleware_stack())


app = _AuditedAPI(
    title="FermPlot API",
    version="0.1.0",
    lifespan=lifespan,
    # scope="function": the guard's exit re-reads the credential and may refuse, and only
    # a function-scoped generator exits before FastAPI sends the response it would refuse.
    dependencies=[
        Depends(enforce_delegated_policy, scope="function"),
        Depends(refuse_nul_characters),
    ],
    responses=UNPROCESSABLE,
)


MULTIPART_PARSE_ERRORS = (
    r"Invalid multipart data\.",
    r"Missing boundary in multipart\.",
    r'The Content-Disposition header field "name" must be provided\.',
    r"Too many (fields|files)\. Maximum number of (fields|files) is \d+\.",
    r"(Part|Field) exceeded maximum size of \d+KB\.",
)


def _declare_body_parse_refusal(document: dict[str, Any]) -> None:
    """Declare 400 parse errors on operations with a request body.

    Multipart operations also include Starlette's form-parser failure messages.
    """
    schemas = document["components"]["schemas"]
    multipart_pattern = "|".join([re.escape(BODY_PARSE_ERROR), *MULTIPART_PARSE_ERRORS])
    for name, detail in (
        ("BodyParseError", {"type": "string", "const": BODY_PARSE_ERROR}),
        ("MultipartParseError", {"type": "string", "pattern": f"^({multipart_pattern})$"}),
    ):
        schemas[name] = {
            "type": "object",
            "required": ["detail"],
            "properties": {"detail": detail},
            "additionalProperties": False,
        }
    for path_item in document["paths"].values():
        for operation in path_item.values():
            if "requestBody" not in operation:
                continue
            multipart = "multipart/form-data" in operation["requestBody"]["content"]
            name = "MultipartParseError" if multipart else "BodyParseError"
            declare_bodies(
                operation,
                400,
                "The request body cannot be parsed",
                {"$ref": f"#/components/schemas/{name}"},
            )


def _openapi() -> dict[str, Any]:
    document = app.openapi_schema
    if document is None:
        document = FastAPI.openapi(app)
        _declare_body_parse_refusal(document)
        routes = tuple(iter_route_contexts(app.routes))
        declare_idempotency_keys(routes, document)
        declare_shared_refusals(routes, document)
    return document


app.openapi = _openapi


def _custom_rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    logger.warning(
        "Rate limit exceeded",
        extra={
            "client_ip": getattr(request, "_client_ip", "unknown"),
            "path": request.url.path,
            "limit": exc.detail,
        },
    )
    refusal = Refusal(
        RefusalKind.RATE_LIMITED, text="Rate limit exceeded", headers={"Retry-After": "60"}
    )
    return refusal_response(refusal, limit=exc.detail)


# Substring match so fields like confirm_password are redacted: Pydantic echoes rejected
# input values in 422 responses, which would otherwise leak submitted credentials.
SECRET_FIELD_NEEDLES = ("password", "passwd", "pwd", "secret", "credential")


def _is_secret_field(name: object) -> bool:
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
            key: (REDACTED if _is_secret_field(key) else _redacted_input(item, whole_body=False))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redacted_input(item, whole_body=whole_body) for item in value]
    if whole_body and isinstance(value, (str, bytes)):
        return REDACTED
    return value


def _validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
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


app.state.limiter = limiter
app.exception_handler(RateLimitExceeded)(_custom_rate_limit_handler)
app.exception_handler(RequestValidationError)(_validation_error_handler)
app.exception_handler(Refusal)(refusal_handler)
# Innermost: it matches the route the router will pick and sees the response it returns.
app.add_middleware(DelegatedPolicyMiddleware)
if performance_timing_enabled():
    app.add_middleware(PerformanceTimingMiddleware)
# Added before CORS so the preflight OPTIONS is answered by
# CORSMiddleware, and a refused POST still carries CORS headers on its 403.
app.add_middleware(TrustedOriginMiddleware)

# The same list is the CSRF check's trusted set (app.core.origins).
cors_origins = allowed_origins()
development = os.getenv("ENV", "production") == "development"

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"] if development else ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"]
    if development
    else [
        "Authorization",
        "Content-Type",
        "X-API-Key",
        WORKSPACE_ID_HEADER,
        "If-Match",
        IDEMPOTENCY_KEY_HEADER,
    ],
    expose_headers=[
        "ETag",
        RECEIPT_ID_HEADER,
        REPLAYED_HEADER,
        "Location",
        "Retry-After",
        "X-Export-Notice",
    ],
)
if development:
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=development_hosts(cors_origins), www_redirect=False
    )

app.include_router(upload.router, prefix="/api", tags=["upload"])
app.include_router(source_files.router, prefix="/api", tags=["upload"])
app.include_router(source_file_preview.router, prefix="/api", tags=["upload"])
app.include_router(source_file_station.router, prefix="/api", tags=["upload"])
app.include_router(assay_reader_keys.router, prefix="/api", tags=["upload"])
app.include_router(profile_library.router, prefix="/api", tags=["upload"])
app.include_router(source_profiles.router, prefix="/api", tags=["upload"])
app.include_router(source_file_split.router, prefix="/api", tags=["upload"])
app.include_router(source_file_batches.router, prefix="/api", tags=["upload"])
app.include_router(auth.router, prefix="/api", tags=["auth"])
app.include_router(oidc.router, prefix="/api", tags=["auth"])
app.include_router(auth_recovery.router, prefix="/api", tags=["auth"])
app.include_router(browser_errors.router, prefix="/api", tags=["browser-errors"])
app.include_router(api_tokens.router, prefix="/api", tags=["api-tokens"])
app.include_router(capabilities.router, prefix="/api", tags=["capabilities"])
app.include_router(catalogue_status.router, prefix="/api", tags=["catalogue"])
app.include_router(audit.router, prefix="/api", tags=["audit"])
app.include_router(workspace_export.router, prefix="/api", tags=["workspace-export"])
app.include_router(curation.router, prefix="/api", tags=["curation"])
app.include_router(data.router, prefix="/api", tags=["data"])
app.include_router(experiment_moves.router, prefix="/api", tags=["experiments"])
app.include_router(experiments.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_export.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_duplicate.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_analysis_plans.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_design.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_membership.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_lifecycle.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_responses.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_effects.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_planner.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_response_history.router, prefix="/api", tags=["experiments"])
app.include_router(experiment_references.router, prefix="/api", tags=["experiments"])
app.include_router(response_input_discovery.router, prefix="/api", tags=["experiments"])
app.include_router(response_preview.router, prefix="/api", tags=["experiments"])
app.include_router(runs.router, prefix="/api", tags=["runs"])
app.include_router(run_pca.router, prefix="/api", tags=["runs"])
app.include_router(run_export.router, prefix="/api", tags=["runs"])
app.include_router(event_import.router, prefix="/api", tags=["runs"])
app.include_router(run_facts.router, prefix="/api", tags=["runs"])
app.include_router(run_gas.router, prefix="/api", tags=["runs"])
app.include_router(run_volumes.router, prefix="/api", tags=["runs"])
app.include_router(vessels.router, prefix="/api", tags=["vessels"])
app.include_router(run_setups.router, prefix="/api", tags=["runs"])
app.include_router(run_solutions.router, prefix="/api", tags=["runs"])
app.include_router(run_calibrations.router, prefix="/api", tags=["runs"])
app.include_router(seed_links.router, prefix="/api", tags=["runs"])
app.include_router(notes.router, prefix="/api", tags=["notes"])
app.include_router(run_opening_amounts.router, prefix="/api", tags=["runs"])
app.include_router(scientific_queries.router, prefix="/api", tags=["scientific-queries"])
app.include_router(artifacts.router, prefix="/api", tags=["artifacts"])
app.include_router(artifact_requests.router, prefix="/api", tags=["artifacts"])
app.include_router(reference_sets.router, prefix="/api", tags=["runs"])
app.include_router(boards.router, prefix="/api", tags=["boards"])
app.include_router(artifact_templates.router, prefix="/api", tags=["templates"])
app.include_router(report_publications.router, prefix="/api", tags=["reports"])
app.include_router(samples.router, prefix="/api", tags=["samples"])
app.include_router(analysis.router, prefix="/api", tags=["analysis"])
app.include_router(analysis_choices.router, prefix="/api", tags=["analysis-choices"])
app.include_router(balance_methods.router, prefix="/api", tags=["balance-methods"])
app.include_router(analysis_conventions.router, prefix="/api", tags=["analysis-conventions"])
app.include_router(docs.router, prefix="/api/docs", tags=["documentation"])
app.include_router(metric_mappings.router, prefix="/api", tags=["metric-mappings"])
app.include_router(source_changes.router, prefix="/api", tags=["data-sources"])
app.include_router(clock_alignment.router, prefix="/api", tags=["data-sources"])
app.include_router(channel_rules.router, prefix="/api", tags=["data-sources"])
app.include_router(response_input_discovery.metric_router, prefix="/api", tags=["metrics"])
app.include_router(response_input_discovery.run_router, prefix="/api", tags=["runs"])
app.include_router(growth_suggestion.router, prefix="/api", tags=["runs"])
app.include_router(metrics.router, prefix="/api", tags=["metrics"])
app.include_router(metric_reads.router, prefix="/api", tags=["metrics"])
app.include_router(units.router, prefix="/api", tags=["units"])
app.include_router(organisms.router, prefix="/api", tags=["organisms"])
app.include_router(species.router, prefix="/api", tags=["species"])
app.include_router(settings.router, prefix="/api", tags=["settings"])
app.include_router(ingestion.router, prefix="/api", tags=["ingestion"])
app.include_router(users.router, prefix="/api", tags=["users"])
app.include_router(access_requests.router, prefix="/api", tags=["access-requests"])
app.include_router(activity.router, prefix="/api", tags=["activity"])


@app.get("/", response_model=None)
def read_root() -> dict[str, str]:
    """Return basic service status for the API root."""
    return {"message": "FermPlot API is running"}


@app.get("/health", response_model=None)
def health_check(db: Session = Depends(get_db)) -> dict[str, str] | JSONResponse:
    """Return readiness status after verifying database connectivity."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": "disconnected"},
        )

    return {"status": "healthy", "database": "connected"}
