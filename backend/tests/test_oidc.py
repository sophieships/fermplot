"""Browser redirects, real PKCE and signed ID tokens from a loopback provider."""

import json
from base64 import b64encode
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

from app.db.database import SessionLocal
from app.models.domain import OidcAttempt, User
from tests.factories.access_requests import commit_access_request
from tests.factories.credentials import (
    LOGIN,
    LOGOUT,
    PASSWORD,
    REFRESH,
    account,
    recovery_token,
    redeem,
)
from tests.factories.credentials import credential_client as credential_client
from tests.factories.users import login_mode as login_mode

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
        key = _key()
        kid = "one"
        overrides: ClassVar[dict] = {}
        exchanges = 0
        unavailable = False
        wrong_key = False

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
            self.reply(id_token=signed, access_token=token_urlsafe(), token_type="Bearer")

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        issuer = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setenv("ALLOWED_ORIGINS", ORIGIN)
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


def _begin(client, link=False):
    response = client.post(
        START,
        params={"link": link, "next": "//outside.example"},
        headers={"Origin": ORIGIN},
        follow_redirects=False,
    )
    assert response.status_code == 303
    destination = response.headers["location"]
    assert destination.startswith("http://127.0.0.1:"), destination
    if link:
        assert parse_qs(urlsplit(destination).query)["prompt"] == ["login"]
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
    assert _finish(client, _begin(client, link=True)) == "/login?oidc=linked"
    client.post(LOGOUT)
    assert redeem(client, "invite", invitation).status_code == 400
    assert _finish(client, _begin(client)) == "/runs"
    assert client.get("/api/auth/me").json()["id"] == str(owner)
