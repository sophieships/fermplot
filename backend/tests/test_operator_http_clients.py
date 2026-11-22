"""The operator tools' HTTP clients against a local stand-in deployment on 127.0.0.1."""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from app.db.seed_demo_corpus import (
    USER_AGENT,
    DemoCorpusError,
    DemoSeedApi,
    UrllibTransport,
    select_workspace,
)
from app.db.study_api import StudyApi

CREDENTIALS = {"email": "operator@fermplot.test", "password": "correct horse"}
SESSION = "session=operator-token"
WORKSPACE_ID = "00000000-0000-4000-8000-00000000c0de"
PRINCIPAL = {
    "id": "00000000-0000-4000-8000-0000000000aa",
    "workspaces": [
        {"slug": "other", "id": "00000000-0000-4000-8000-000000000001"},
        {"slug": "demo", "id": WORKSPACE_ID},
    ],
}
RUNS = [{"id": f"run-{index}", "name": f"r{index}", "origin_ts_utc": None} for index in range(3)]
PAGE_CAP = 2


class _Deployment(BaseHTTPRequestHandler):
    requests: list[tuple[str, str, dict]]

    def log_message(self, *args):
        pass

    def _reply(self, status, payload=None, headers=()):
        body = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self):
        self.requests.append((self.command, self.path, dict(self.headers)))
        return self.headers.get("Cookie") == SESSION

    def do_POST(self):
        signed_in = self._record()
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/api/auth/login":
            if json.loads(body) != CREDENTIALS:
                return self._reply(401, {"detail": {"code": "invalid_credentials"}})
            return self._reply(200, PRINCIPAL, [("Set-Cookie", f"{SESSION}; Path=/; HttpOnly")])
        if self.path == "/api/auth/logout" and signed_in:
            return self._reply(204)
        return self._reply(401 if not signed_in else 404, {"detail": "refused"})

    def do_GET(self):
        if not self._record():
            return self._reply(401, {"detail": {"code": "not_authenticated"}})
        url = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        offset, limit = int(query["offset"]), min(int(query["limit"]), PAGE_CAP)
        if url.path == "/api/runs":
            return self._reply(200, {"runs": RUNS[offset : offset + limit], "total": len(RUNS)})
        if url.path == "/api/experiments/E1/response-jobs" and query["batch_id"] == "B1":
            return self._reply(200, {"jobs": [{"state": "succeeded"}], "total": 1})
        return self._reply(404, {"detail": "missing"})


@pytest.fixture
def deployment():
    seen: list[tuple[str, str, dict]] = []
    handler = type("Deployment", (_Deployment,), {"requests": seen})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_the_seeder_lists_runs_on_the_session_its_sign_in_opened(deployment):
    base_url, seen = deployment
    api = DemoSeedApi(base_url, UrllibTransport())

    workspace_id = select_workspace(api.login(**CREDENTIALS), "demo")
    runs = api.existing_runs(workspace_id)

    assert workspace_id == WORKSPACE_ID
    assert sorted(runs) == ["r0", "r1", "r2"]
    assert {headers["User-Agent"] for _, _, headers in seen} == {USER_AGENT}


def test_a_refused_sign_in_reaches_the_seeder_as_the_servers_answer(deployment):
    base_url, _ = deployment
    api = DemoSeedApi(base_url, UrllibTransport())

    with pytest.raises(DemoCorpusError, match="HTTP 401.*invalid_credentials"):
        api.login(CREDENTIALS["email"], "wrong")


def test_an_unreachable_deployment_is_a_seeding_error():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    api = DemoSeedApi(f"http://127.0.0.1:{port}", UrllibTransport())

    with pytest.raises(DemoCorpusError, match="Cannot reach"):
        api.login(**CREDENTIALS)


def test_the_study_adapter_works_in_its_workspace_and_signs_out(deployment):
    base_url, seen = deployment
    api = StudyApi(base_url + "/", CREDENTIALS, "demo")

    runs = api.page("/api/runs", "runs")
    jobs = api.wait_batch("E1", "B1", 1)
    api.close()

    assert (api.principal_id, api.workspace_id) == (PRINCIPAL["id"], WORKSPACE_ID)
    assert [run["name"] for run in runs] == ["r0", "r1", "r2"]
    assert jobs == [{"state": "succeeded"}]
    login, *reads, logout = seen
    assert login[2]["Origin"] == base_url
    assert {headers["X-Workspace-ID"] for _, _, headers in reads} == {WORKSPACE_ID}
    assert logout[:2] == ("POST", "/api/auth/logout")
    assert logout[2]["Cookie"] == SESSION


def test_the_study_adapter_keeps_the_session_a_pending_job_still_needs(deployment):
    base_url, seen = deployment
    api = StudyApi(base_url, CREDENTIALS, "demo")
    api.pending_jobs = True

    api.close()

    assert [path for _, path, _ in seen] == ["/api/auth/login"]


def test_a_refused_study_command_names_the_servers_status(deployment):
    base_url, _ = deployment
    api = StudyApi(base_url, CREDENTIALS, "demo")

    with pytest.raises(RuntimeError, match="/api/missing.*HTTP 404"):
        api.request("GET", "/api/missing?offset=0&limit=1")
