"""Browser redirects, real PKCE and signed ID tokens from a loopback provider."""

import json
import sys
from base64 import b64encode
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from secrets import token_urlsafe
from threading import Thread
from time import time
from typing import ClassVar
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

import jwt
import jwt.algorithms
import pytest
import requests
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from sqlalchemy import select

from app.auth import JWT_ACCESS_COOKIE
from app.core.rate_limit import LOGIN_LIMIT, limiter
from app.core.tokens import issue_access_token
from app.db.bootstrap_admin import main as account_command
from app.db.database import SessionLocal
from app.models.domain import OidcAttempt, User
from tests.factories.access_requests import commit_access_request
from tests.factories.credentials import (
    DEMO,
    LOGIN,
    LOGOUT,
    PASSWORD,
    REFRESH,
    REPLACEMENT,
    account,
    recovery_token,
    redeem,
)
from tests.factories.credentials import credential_client as credential_client
from tests.factories.credentials import demo_account as demo_account
from tests.factories.users import login_mode as login_mode
from tests.factories.users import user_path

pytestmark = [pytest.mark.integration, pytest.mark.core]
ORIGIN = "https://beta.example"
CALLBACK = ORIGIN + "/api/auth/oidc/callback"
START = "/api/auth/oidc/start"
FAILED = "/login?oidc=failed"
EMAIL = "ada@example.com"


def _key():
    return generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def institution(monkeypatch, login_mode):
    secret = token_urlsafe()
    basic = "Basic " + b64encode(f"lab:{secret}".encode()).decode()
    codes = {}

    class Provider(BaseHTTPRequestHandler):
        issuer: ClassVar[str]
        key = _key()
        kid = "one"
        overrides: ClassVar[dict] = {}
        exchanges = 0
        unavailable = False
        wrong_key = False
        metadata: ClassVar[dict] = {}
        include_access_token = True

        def log_message(self, format: str, *args):
            pass

        def reply(self, **fields):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(fields).encode())

        def do_GET(self):
            if self.unavailable:
                return self.send_error(503)
            path = urlsplit(self.path)
            if path.path == "/.well-known/openid-configuration":
                return self.reply(
                    issuer=issuer,
                    authorization_endpoint=issuer + "/authorize",
                    token_endpoint=issuer + "/token",
                    jwks_uri=issuer + "/keys",
                    **self.metadata,
                )
            if path.path == "/keys":
                public = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
                return self.reply(keys=[{**public, "kid": self.kid, "alg": "RS256"}])
            if path.path != "/authorize":
                return self.send_error(404)
            params = parse_qs(path.query)
            if (
                params["redirect_uri"] != [CALLBACK]
                or params["client_id"] != ["lab"]
                or params["response_type"] != ["code"]
                or params["code_challenge_method"] != ["S256"]
            ):
                return self.send_error(400)
            code = token_urlsafe()
            codes[code] = params
            self.send_response(302)
            self.send_header(
                "Location", CALLBACK + "?" + urlencode({"state": params["state"][0], "code": code})
            )
            self.end_headers()

        def do_POST(self):
            Provider.exchanges += 1
            fields = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            params = codes.pop(fields["code"][0], None)
            if (
                self.path != "/token"
                or self.headers.get("Authorization") != basic
                or not params
                or fields["redirect_uri"] != [CALLBACK]
                or fields["grant_type"] != ["authorization_code"]
                or create_s256_code_challenge(fields["code_verifier"][0])
                != params["code_challenge"][0]
            ):
                return self.send_error(400)
            now = int(time())
            claims = dict(
                iss=issuer,
                sub="subject",
                aud="lab",
                nonce=params["nonce"][0],
                iat=now,
                exp=now + 300,
                email=EMAIL,
                email_verified=True,
            )
            signed = jwt.encode(
                {**claims, **self.overrides},
                _key() if self.wrong_key else self.key,
                algorithm="RS256",
                headers={"kid": self.kid},
            )
            extra = {"access_token": token_urlsafe()} if self.include_access_token else {}
            self.reply(id_token=signed, token_type="Bearer", **extra)

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        issuer = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setenv("ALLOWED_ORIGINS", ORIGIN)
        Provider.issuer = issuer
        monkeypatch.setenv("OIDC_ISSUER", issuer)
        monkeypatch.setenv("OIDC_CLIENT_ID", "lab")
        monkeypatch.setenv("OIDC_CLIENT_SECRET", secret)
        monkeypatch.setenv("OIDC_ALLOWED_DOMAINS", "example.org, EXAMPLE.COM")
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield Provider
        finally:
            server.shutdown()
            thread.join(5)


def _begin(client, link=False, prompt="login", password=PASSWORD):
    response = client.post(
        START,
        params={"link": link, "next": "//outside.example"},
        data={"password": password} if link else None,
        headers={"Origin": ORIGIN},
        follow_redirects=False,
    )
    assert response.status_code == 303
    destination = response.headers["location"]
    assert destination.startswith("http://127.0.0.1:"), destination
    if link:
        params = parse_qs(urlsplit(destination).query)
        assert params.get("prompt") == ([prompt] if prompt else None)
        assert "password" not in params
    approved = requests.get(destination, timeout=3, allow_redirects=False)
    assert approved.status_code == 302
    return urlsplit(approved.headers["Location"]).query


def _finish(client, query):
    response = client.get(
        "/api/auth/oidc/callback?" + query + "&next=https://outside.example", follow_redirects=False
    )
    assert response.status_code == 303, response.text
    assert response.headers["referrer-policy"] == "no-referrer"
    return response.headers["location"]


def _login(client, email=EMAIL):
    return client.post(LOGIN, json={"email": email, "password": PASSWORD})


def test_new_account_starts_empty_and_returns_by_subject_after_key_rotation(
    institution, credential_client, monkeypatch
):
    client = credential_client
    assert client.get("/api/auth/mode").json() == {
        "mode": "jwt",
        "privacy_notice_url": None,
        "oidc": "enabled",
    }
    assert _finish(client, _begin(client)) == "/runs"
    principal = client.post(REFRESH).json()
    assert principal["workspaces"] == principal["platform_roles"] == []
    assert principal["email"] == EMAIL
    assert client.post(LOGOUT).status_code == 204
    assert client.get("/api/auth/me").status_code == 401

    institution.key, institution.kid = _key(), "two"
    institution.overrides.update(email="renamed@example.org", email_verified=False)
    monkeypatch.delenv("OIDC_ALLOWED_DOMAINS")
    assert _finish(client, _begin(client)) == "/runs"
    assert client.get("/api/auth/me").json() == principal
    client.post(LOGOUT)
    with SessionLocal() as db:
        db.get_one(User, UUID(principal["id"])).is_active = False
        db.commit()
    assert _finish(client, _begin(client)) == FAILED
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "https://other.example"},
        {"aud": "other"},
        {"exp": 1},
        {"nonce": "different"},
        {"email_verified": False},
        {"email_verified": "true"},
        {"email": "ada@sub.example.com"},
    ],
)
def test_invalid_identity_does_not_create_an_account(institution, credential_client, overrides):
    institution.overrides.update(overrides)
    assert _finish(credential_client, _begin(credential_client)) == FAILED
    assert institution.exchanges == 1
    assert credential_client.get("/api/auth/me").status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(User.id).where(User.email == EMAIL)) is None


def test_state_is_browser_bound_and_spent_even_for_bad_signature(institution, credential_client):
    client = credential_client
    query = _begin(client)
    cookies = dict(client.cookies)
    client.cookies.clear()
    assert _finish(client, query) == FAILED
    assert institution.exchanges == 0
    client.cookies.update(cookies)
    institution.wrong_key = True
    assert _finish(client, query) == FAILED
    institution.wrong_key = False
    assert _finish(client, query) == FAILED
    assert institution.exchanges == 1
    assert client.get("/api/auth/me").status_code == 401


def test_only_same_live_owner_can_link_even_when_email_matches(
    institution, credential_client, monkeypatch
):
    client = credential_client
    user_id = account()
    assert _finish(client, _begin(client)) == FAILED
    assert (
        client.post(
            START + "?link=true", headers={"Origin": ORIGIN}, follow_redirects=False
        ).headers["location"]
        == FAILED
    )
    assert _login(client).status_code == 200
    stale = _begin(client, link=True)
    client.post(LOGOUT)
    assert _login(client).status_code == 200
    assert _finish(client, stale) == FAILED
    institution.overrides.update(email="other@example.org")
    monkeypatch.delenv("OIDC_ALLOWED_DOMAINS")
    assert _finish(client, _begin(client, link=True)) == "/login?oidc=linked"
    client.post(LOGOUT)
    assert _finish(client, _begin(client)) == "/runs"
    assert client.get("/api/auth/me").json()["id"] == str(user_id)
    client.post(LOGOUT)
    institution.overrides.update(sub="someone-else")
    assert _finish(client, _begin(client)) == FAILED


def test_closed_by_default_and_pending_requests_stay_in_review(
    institution, credential_client, monkeypatch
):
    client = credential_client
    monkeypatch.delenv("OIDC_ALLOWED_DOMAINS")
    assert _finish(client, _begin(client)) == FAILED
    commit_access_request(email=EMAIL)
    monkeypatch.setenv("OIDC_ALLOWED_DOMAINS", "example.com")
    assert _finish(client, _begin(client)) == FAILED


def test_admin_password_survives_outage_and_reset_cannot_bypass_policy(
    institution, credential_client, monkeypatch
):
    client = credential_client
    user_id = account()
    account("admin@example.com", platform_roles=("admin",))
    reset = recovery_token("password_reset", user_id)
    monkeypatch.setenv("OIDC_ADMIN_PASSWORD_ONLY", "true")
    institution.unavailable = True
    assert (
        client.post(START, headers={"Origin": ORIGIN}, follow_redirects=False).headers["location"]
        == FAILED
    )
    assert _login(client).status_code == 401
    assert redeem(client, "password_reset", reset).status_code == 400
    assert _login(client, "admin@example.com").status_code == 200


def test_expired_attempt_never_reaches_token_endpoint(institution, credential_client):
    from datetime import UTC, datetime

    query = _begin(credential_client)
    with SessionLocal() as db:
        db.scalars(select(OidcAttempt)).one().expires_at = datetime(2020, 1, 1, tzinfo=UTC)
        db.commit()
    assert _finish(credential_client, query) == FAILED
    assert institution.exchanges == 0


def test_approved_invitation_can_bootstrap_a_link_when_passwords_are_restricted(
    institution, credential_client, monkeypatch
):
    monkeypatch.setenv("OIDC_ADMIN_PASSWORD_ONLY", "true")
    monkeypatch.delenv("OIDC_ALLOWED_DOMAINS")
    client = credential_client
    owner = account(password=None)
    invitation = recovery_token("invite", owner)
    assert redeem(client, "invite", invitation).status_code == 200
    assert _finish(client, _begin(client, link=True, password=REPLACEMENT)) == "/login?oidc=linked"
    client.post(LOGOUT)
    assert redeem(client, "invite", invitation).status_code == 400
    assert _finish(client, _begin(client)) == "/runs"
    assert client.get("/api/auth/me").json()["id"] == str(owner)


def test_provider_clock_skew_and_id_token_only_response(institution, credential_client):
    client = credential_client
    institution.include_access_token = False
    institution.overrides.update(iat=int(time()) + 120)
    assert _finish(client, _begin(client)) == FAILED
    institution.overrides.update(iat=int(time()) + 30)
    assert _finish(client, _begin(client)) == "/runs"


def test_returning_session_skips_discovery_even_with_expired_access(institution, credential_client):
    client = credential_client
    owner = account()
    assert _login(client).status_code == 200
    client.cookies.delete(JWT_ACCESS_COOKIE)
    client.cookies.set(JWT_ACCESS_COOKIE, issue_access_token(owner, ttl=timedelta(minutes=-5)))
    assert client.get("/api/auth/me").status_code == 401
    institution.unavailable = True
    response = client.post(START, headers={"Origin": ORIGIN}, follow_redirects=False)
    assert response.headers["location"] == "/runs"
    assert client.post(REFRESH).json()["id"] == str(owner)


def test_demo_session_can_be_replaced(institution, credential_client, demo_account):
    client = credential_client
    assert client.post(DEMO).json()["demo"]
    assert _finish(client, _begin(client)) == "/runs"
    assert client.get("/api/auth/me").json()["email"] == EMAIL


def test_operator_can_end_linked_access_and_restore_onboarding(
    institution, credential_client, monkeypatch
):
    client = credential_client
    owner = account()
    monkeypatch.delenv("OIDC_ALLOWED_DOMAINS")
    assert _login(client).status_code == 200
    institution.metadata["prompt_values_supported"] = ["none", "select_account"]
    assert (
        _finish(client, _begin(client, link=True, prompt="select_account")) == "/login?oidc=linked"
    )
    first = dict(client.cookies)
    client.cookies.clear()
    assert _finish(client, _begin(client)) == "/runs"
    monkeypatch.setattr(sys, "argv", ["bootstrap_admin", "--unlink-oidc", str(owner)])
    assert account_command() == 0
    assert client.get("/api/auth/me").status_code == 401
    assert client.post(REFRESH).status_code == 401
    client.cookies.update(first)
    assert client.post(REFRESH).status_code == 401
    assert _finish(client, _begin(client)) == FAILED
    assert _login(client).json()["id"] == str(owner)


def test_unfinished_link_can_be_reinvited_only_until_linked(
    institution, credential_client, monkeypatch
):
    client = credential_client
    monkeypatch.setenv("OIDC_ADMIN_PASSWORD_ONLY", "true")
    monkeypatch.delenv("OIDC_ALLOWED_DOMAINS")
    owner = account(password=None)
    account("admin@example.com", platform_roles=("admin",))
    assert redeem(client, "invite", recovery_token("invite", owner)).status_code == 200
    client.post(LOGOUT)
    assert _finish(client, _begin(client)) == FAILED
    assert _login(client, "admin@example.com").status_code == 200
    response = client.post(user_path(owner, "/invite"))
    assert response.status_code == 200, response.text
    token = parse_qs(urlsplit(response.json()["invite_url"]).query)["token"][0]
    client.post(LOGOUT)
    assert redeem(client, "invite", token).status_code == 200
    assert _finish(client, _begin(client, link=True, password=REPLACEMENT)) == "/login?oidc=linked"
    client.post(LOGOUT)
    assert _login(client, "admin@example.com").status_code == 200
    assert client.post(user_path(owner, "/invite")).status_code == 409


def test_refusal_logs_only_stage_and_reason(institution, credential_client, caplog):
    client = credential_client
    assert client.post(START, headers={"Origin": "null"}, follow_redirects=False).status_code == 403
    assert client.post(START, follow_redirects=False).headers["location"] == FAILED
    institution.overrides.update(email_verified=False)
    assert _finish(client, _begin(client)) == FAILED
    institution.unavailable = True
    assert (
        client.post(START, headers={"Origin": ORIGIN}, follow_redirects=False).headers["location"]
        == FAILED
    )
    messages = [r.getMessage() for r in caplog.records if r.name == "app.api.endpoints.oidc"]
    assert messages == [
        "OIDC refused stage=start reason=origin_mismatch",
        "OIDC refused stage=resolve reason=unverified_or_missing_email",
        "OIDC refused stage=authorize reason=HTTPError",
    ]


def test_link_requires_current_password_and_reports_the_stored_identity(
    institution, credential_client, caplog
):
    client = credential_client
    account()
    assert _login(client).status_code == 200
    for data in ({}, {"password": "incorrect"}):
        response = client.post(
            START + "?link=true", data=data, headers={"Origin": ORIGIN}, follow_redirects=False
        )
        assert response.headers["location"] == FAILED
        assert "set-cookie" not in response.headers
    assert caplog.text.count("reason=invalid_link_password") == 2
    with SessionLocal() as db:
        assert db.scalar(select(OidcAttempt.digest)) is None

    institution.metadata["prompt_values_supported"] = ["none", "consent"]
    assert _finish(client, _begin(client, link=True, prompt=None)) == "/login?oidc=linked"
    assert "oidc_identity" not in client.get("/api/auth/me").json()
    assert client.get("/api/auth/me?include_oidc=true").json()["oidc_identity"] == {
        "issuer": institution.issuer,
        "subject": "subject",
    }


def test_link_and_local_login_share_the_password_budget(
    institution, credential_client, monkeypatch
):
    client = credential_client
    account()
    assert _login(client).status_code == 200
    limiter.reset()
    monkeypatch.setattr(limiter, "enabled", True)
    for _ in range(int(LOGIN_LIMIT.split("/")[0])):
        response = client.post(
            START + "?link=true",
            data={"password": "incorrect"},
            headers={"Origin": ORIGIN},
            follow_redirects=False,
        )
        assert response.headers["location"] == FAILED
    assert _login(client).status_code == 429
    assert client.post(START, headers={"Origin": ORIGIN}, follow_redirects=False).status_code == 303
