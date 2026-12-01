"""Pytest plugin: fixtures for local files and a local HTTP server, using no app or database."""

import os
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.fixture
def write_csv(tmp_path):
    """Write CSV text or a DataFrame to a new file under `tmp_path` and return its path."""

    def write(content) -> str:
        path = tmp_path / f"{uuid4().hex}.csv"
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8")
        else:
            content.to_csv(path, index=False)
        return str(path)

    return write


AMBR_FIXTURES = Path(__file__).parent / "fixtures" / "ambr"


@pytest.fixture
def ambr_station_zip(tmp_path):
    """Pack the FCIC_AMBR_05 B01 fixture members into a station ZIP under `tmp_path`.

    History members sit under `01/`. `changes` maps a member path to new bytes, or to
    None to leave it out; `order` reorders the member paths before writing.
    """

    def build(changes=None, *, order=None, compression=zipfile.ZIP_DEFLATED) -> Path:
        members = {
            (f"01/{p.name}" if p.name.endswith(".all.csv") else p.name): p.read_bytes()
            for p in sorted(AMBR_FIXTURES.iterdir())
            if p.name != "NOTICE"
        }
        for member, data in (changes or {}).items():
            if data is None:
                members.pop(member)
            else:
                members[member] = data
        path = tmp_path / f"{uuid4().hex}.zip"
        with zipfile.ZipFile(path, "w", compression) as archive:
            for member in (order or list)(list(members)):
                archive.writestr(member, members[member])
        return path

    return build


@pytest.fixture
def github_api():
    """Start local GitHub REST doubles that answer through a route the test supplies.

    ``route(method, path, headers, body)`` returns ``(status, payload)`` or
    ``(status, payload, headers)``; a dict or list payload is sent as JSON and
    ``None`` answers 404.
    """
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    started = []

    def serve(route):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                status, payload, *extra = route(self.command, self.path, self.headers, body) or (
                    404,
                    b"",
                )
                headers = list(extra[0]) if extra else []
                if not isinstance(payload, bytes):
                    payload = json.dumps(payload).encode()
                    headers.append(("Content-Type", "application/json"))
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = answer

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        thread.start()
        started.append((server, thread))
        return f"http://127.0.0.1:{server.server_port}"

    yield serve
    for server, thread in started:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.fixture
def golden():
    """Compare text with a committed golden file, or rewrite the file when GOLDEN_UPDATE is set."""

    def check(path: Path, actual: str, target: str) -> None:
        if os.getenv("GOLDEN_UPDATE"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(actual.encode())
            return
        expected = path.read_bytes().decode() if path.exists() else None
        assert actual == expected, (
            f"{path.name} differs from the committed golden file; if the change is "
            f"intended, run `make {target}` and commit the result"
        )

    return check
