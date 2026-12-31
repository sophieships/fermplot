"""The installation's single OpenID Connect relying party."""

import os
from dataclasses import dataclass, field
from typing import Any, cast
from urllib.parse import urlsplit

import requests
from authlib.integrations.requests_client import OAuth2Session
from authlib.oidc.core import CodeIDToken
from joserfc import jwt
from joserfc.jwk import KeySet, KeySetSerialization

from app.core.auth_config import AuthMode, get_auth_mode
from app.core.env import env_bool

CALLBACK = "/api/auth/oidc/callback"


def _endpoint(url: str) -> str:
    parts = urlsplit(url)
    local = os.getenv("ENV") == "development" and parts.hostname == "127.0.0.1"
    if (
        parts.hostname is None
        or parts.username is not None
        or parts.fragment
        or "\\" in url
        or (parts.scheme != "https" and not (local and parts.scheme == "http"))
    ):
        raise ValueError("Invalid OIDC endpoint")
    return url


def _document(url: str) -> dict[str, Any]:
    response = requests.get(_endpoint(url), timeout=5, allow_redirects=False)
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError("OIDC document unavailable")
    return response.json()


@dataclass(frozen=True)
class Provider:
    issuer: str
    client_id: str
    secret: str = field(repr=False)
    origin: str
    domains: frozenset[str]
    admin_password_only: bool

    def _discover(self) -> dict[str, Any]:
        metadata = _document(self.issuer.rstrip("/") + "/.well-known/openid-configuration")
        if metadata["issuer"] != self.issuer:
            raise ValueError("Unexpected discovery issuer")
        return metadata

    def _client(self, metadata: dict[str, Any]) -> OAuth2Session:
        methods = metadata.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
        method = next(m for m in ("client_secret_basic", "client_secret_post") if m in methods)
        return OAuth2Session(
            self.client_id,
            self.secret,
            token_endpoint_auth_method=method,
            redirect_uri=self.origin + CALLBACK,
            scope="openid email",
            code_challenge_method="S256",
            default_timeout=5,
        )

    def _link_prompt(self, metadata: dict[str, Any]) -> str | None:
        prompts = metadata.get("prompt_values_supported")
        if prompts is None:
            return "select_account" if self.issuer == "https://accounts.google.com" else "login"
        return next((prompt for prompt in ("login", "select_account") if prompt in prompts), None)

    def authorize(self, nonce: str, verifier: str, *, link: bool) -> tuple[str, str]:
        metadata = self._discover()
        prompt = self._link_prompt(metadata) if link else None
        with self._client(metadata) as client:
            return client.create_authorization_url(
                _endpoint(metadata["authorization_endpoint"]),
                nonce=nonce,
                code_verifier=verifier,
                **({"prompt": prompt} if prompt is not None else {}),
            )

    def exchange(self, code: str, nonce: str, verifier: str) -> CodeIDToken:
        metadata = self._discover()
        with self._client(metadata) as client:
            token = client.fetch_token(
                _endpoint(metadata["token_endpoint"]),
                grant_type="authorization_code",
                code=code,
                code_verifier=verifier,
                allow_redirects=False,
            )
        # Fetch on each exchange so newly published and withdrawn keys take effect together.
        keys = KeySet.import_key_set(cast(KeySetSerialization, _document(metadata["jwks_uri"])))
        decoded = jwt.decode(token["id_token"], keys, algorithms=["RS256"])
        claims = CodeIDToken(
            decoded.claims,
            decoded.header,
            options={"iss": {"value": self.issuer}, "sub": {"essential": True}},
            params={
                "client_id": self.client_id,
                "nonce": nonce,
                "access_token": token.get("access_token"),
            },
        )
        claims.validate(leeway=60)
        return claims


def provider() -> Provider | None:
    issuer = os.getenv("OIDC_ISSUER", "").strip()
    client_id = os.getenv("OIDC_CLIENT_ID", "").strip()
    secret = os.getenv("OIDC_CLIENT_SECRET", "")
    domains = frozenset(
        filter(None, (d.strip().lower() for d in os.getenv("OIDC_ALLOWED_DOMAINS", "").split(",")))
    )
    restricted = env_bool(
        "OIDC_ADMIN_PASSWORD_ONLY",
        default=False,
        minimum=None,
        blank="strip",
        true_values={"true"},
        false_values={"false"},
    )
    if not (issuer or client_id or secret or domains or restricted):
        return None
    origin = os.getenv("PUBLIC_APP_URL", "").strip().rstrip("/")
    if not (issuer and client_id and secret.strip() and origin and get_auth_mode() == AuthMode.JWT):
        raise RuntimeError("OIDC requires JWT mode, issuer, client ID, secret and PUBLIC_APP_URL")
    if (
        len(issuer) > 512
        or "?" in _endpoint(issuer)
        or urlsplit(_endpoint(origin)).path
        or "?" in origin
    ):
        raise RuntimeError("Use an OIDC issuer without a query and a public origin without a path")
    return Provider(issuer, client_id, secret, origin, domains, restricted)
