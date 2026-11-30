"""The operator session against a real http server that sets a ``Secure`` session cookie."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.db.operator_session import operator_session


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        self.send_response(200)
        self.send_header("Set-Cookie", "access=token; Path=/; Secure; HttpOnly; SameSite=Lax")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        body = json.dumps(
            {"cookie": self.headers.get("Cookie"), "origin": self.headers.get("Origin")}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_a_secure_cookie_from_a_loopback_http_server_is_sent_back(server: str):
    base_url = f"http://{server}"
    session = operator_session(base_url, "test/1")

    session.post(f"{base_url}/api/auth/login", timeout=5).raise_for_status()
    echoed = session.get(f"{base_url}/api/auth/me", timeout=5).json()

    assert echoed == {"cookie": "access=token", "origin": base_url}


def test_a_secure_cookie_is_not_sent_to_a_non_loopback_http_host(server: str):
    base_url = "http://fermplot.test"
    session = operator_session(base_url, "test/1")
    session.trust_env = False
    proxies = {"http": f"http://{server}"}

    session.post(f"{base_url}/api/auth/login", proxies=proxies, timeout=5).raise_for_status()
    echoed = session.get(f"{base_url}/api/auth/me", proxies=proxies, timeout=5).json()

    assert len(session.cookies) == 1
    assert echoed == {"cookie": None, "origin": base_url}
