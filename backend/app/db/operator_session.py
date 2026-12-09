"""HTTP session for the operator tools that drive a deployment through its public API."""

from http.cookiejar import Cookie, DefaultCookiePolicy
from typing import cast
from urllib.parse import urlsplit
from urllib.request import Request

import requests
from requests.cookies import MockRequest

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class _LoopbackSecureCookiePolicy(DefaultCookiePolicy):
    """Return ``Secure`` cookies over plain http to a loopback host, as browsers do."""

    def return_ok_secure(self, cookie: Cookie, request: Request | MockRequest) -> bool:
        """Allow a ``Secure`` cookie to a loopback host; defer to the default elsewhere."""
        if urlsplit(request.get_full_url()).hostname in LOOPBACK_HOSTS:
            return True
        return super().return_ok_secure(cookie, cast(Request, request))


class OperatorSession(requests.Session):
    """A ``requests`` session that sends the deployment's ``Secure`` cookies to a tunnel."""

    def __init__(self) -> None:
        super().__init__()
        self.cookies.set_policy(_LoopbackSecureCookiePolicy())

    def prepare_request(self, request: requests.Request) -> requests.PreparedRequest:
        """Prepare ``request`` with the cookies the loopback policy allows."""
        prepared = super().prepare_request(request)
        # requests merges the cookies into a new jar with the default policy, which drops
        # Secure cookies to http://127.0.0.1; redirects reuse this jar too.
        jar = prepared._cookies
        if jar is None:
            return prepared
        jar.set_policy(self.cookies.get_policy())
        prepared.headers.pop("Cookie", None)
        prepared.prepare_cookies(jar)
        return prepared


def operator_session(base_url: str, user_agent: str) -> requests.Session:
    """Return a session whose writes pass the deployment's trusted-origin check."""
    session = OperatorSession()
    session.headers.update(
        {
            "User-Agent": user_agent,
            "Origin": base_url.rstrip("/"),
            "Accept": "application/json",
        }
    )
    return session
