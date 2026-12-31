"""Browser-only institutional sign-in and authenticated account linking."""

from datetime import timedelta
from secrets import token_urlsafe
from uuid import UUID

from authlib.common.errors import AuthlibBaseError
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from joserfc.errors import JoseError
from requests import RequestException
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.api.refusals import coded_refusal, refusal_responses
from app.api.session_cookies import (
    JWT_REFRESH_COOKIE,
    SignedIn,
    cookies_require_https,
    publish_session,
    signed_in,
)
from app.core.clock import statement_time
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.oidc import Provider, provider
from app.core.rate_limit import LOGIN_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import OidcAttempt
from app.services.global_commands import run_global_command
from app.services.oidc import SignInDenied, link_owner, resolve_identity
from app.services.sessions import live_session_user, start_session
from app.services.users import lock_identity_writes

router = APIRouter(
    prefix="/auth/oidc",
    responses=refusal_responses(404, "Institutional sign-in is off", coded_refusal("not_found")),
)
_LIFETIME = 600
_FAILED = "/login?oidc=failed"
_PROVIDER_ERRORS = (
    AuthlibBaseError,
    JoseError,
    RequestException,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    StopIteration,
)


def _configured() -> Provider:
    config = provider()
    if config is None:
        raise Refusal(RefusalKind.NOT_FOUND, "not_found")
    return config


def _cookie() -> str:
    return "__Host-fermplot_oidc" if cookies_require_https() else "fermplot_oidc"


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(
        url,
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def _digest(config: Provider, state: str, browser: str) -> str:
    return canonical_digest(
        [config.issuer, config.client_id, config.origin, state, browser], ARTIFACT_V1
    )


@router.post("/start", response_class=RedirectResponse, status_code=303)
@limiter.limit(LOGIN_LIMIT)
def start_oidc(
    request: Request, link: bool = False, db: Session = Depends(get_db)
) -> RedirectResponse:
    config = _configured()
    if request.headers.get("origin") != config.origin:
        return _redirect(_FAILED)
    nonce, verifier, browser = token_urlsafe(32), token_urlsafe(48), token_urlsafe(32)
    try:
        url, state = config.authorize(nonce, verifier, link=link)
    except _PROVIDER_ERRORS:
        return _redirect(_FAILED)

    def begin(_deadline: float) -> None:
        refresh = request.cookies.get(JWT_REFRESH_COOKIE)
        session_id = None
        if link:
            _, session_id = link_owner(db, refresh)
        elif live_session_user(db, refresh) is not None:
            raise SignInDenied
        db.execute(delete(OidcAttempt).where(OidcAttempt.expires_at <= statement_time()))
        db.add(
            OidcAttempt(
                digest=_digest(config, state, browser),
                expires_at=statement_time() + timedelta(seconds=_LIFETIME),
                nonce=nonce,
                verifier=verifier,
                link_session=session_id,
            )
        )

    try:
        run_global_command(db, "credential", handler=begin, identity_errors=True)
    except SignInDenied:
        return _redirect(_FAILED)
    response = _redirect(url)
    response.set_cookie(
        _cookie(),
        browser,
        max_age=_LIFETIME,
        secure=cookies_require_https(),
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/callback", response_class=RedirectResponse, status_code=303)
@limiter.limit(LOGIN_LIMIT)
def finish_oidc(request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    config = _configured()
    query = request.query_params
    state, browser = query.get("state"), request.cookies.get(_cookie())
    if state is None or browser is None or len(query.getlist("state")) != 1:
        return _redirect(_FAILED)
    digest = _digest(config, state, browser)

    def consume(_deadline: float) -> tuple[str, str, UUID | None] | None:
        row = db.execute(
            delete(OidcAttempt)
            .where(OidcAttempt.digest == digest, OidcAttempt.expires_at > statement_time())
            .returning(OidcAttempt.nonce, OidcAttempt.verifier, OidcAttempt.link_session)
        ).one_or_none()
        return None if row is None else (row.nonce, row.verifier, row.link_session)

    # Commit consumption before network I/O. Even a failed exchange retires the state.
    attempt = run_global_command(db, "credential", handler=consume, identity_errors=True)
    if attempt is None or "error" in query or len(query.getlist("code")) != 1 or not query["code"]:
        return _redirect(_FAILED)
    nonce, verifier, link_session = attempt
    try:
        claims = config.exchange(query["code"], nonce, verifier)
    except _PROVIDER_ERRORS:
        return _redirect(_FAILED)

    def complete(_deadline: float) -> SignedIn | None:
        refresh = request.cookies.get(JWT_REFRESH_COOKIE)
        owner = None
        if link_session is not None:
            owner, _ = link_owner(db, refresh, link_session)
        elif live_session_user(db, refresh) is not None:
            raise SignInDenied
        user = resolve_identity(db, request, config, claims, owner)
        if owner is not None:
            return None
        session, token = start_session(db, user, request=request)
        return signed_in(db, user, session.id, token)

    try:
        result = run_global_command(
            db,
            "credential",
            handler=complete,
            identity_errors=True,
            serializer=lambda: lock_identity_writes(db),
        )
    except SignInDenied:
        return _redirect(_FAILED)
    response = _redirect("/runs" if result else "/login?oidc=linked")
    response.delete_cookie(_cookie(), secure=cookies_require_https(), httponly=True)
    if result:
        publish_session(response, result)
    return response
