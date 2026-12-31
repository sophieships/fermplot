"""Observe the portable uploader over HTTP with independent wall and elapsed clocks."""

import io
import json
import sqlite3
import ssl
import subprocess
from contextlib import closing, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest

from app.portable.fermplot.watch import Watcher


@pytest.fixture
def receiver(tmp_path, monkeypatch, request):
    monkeypatch.setenv("HOME", str(tmp_path))
    token = tmp_path / "token"
    token.write_text(f"{uuid4()}.fp_" + "a" * 43)
    folder = tmp_path / "Controller"
    folder.mkdir()
    attempts = []
    replies = []

    class Receive(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            key = self.headers["Idempotency-Key"]
            attempts.append(key)
            status = replies.pop(0) if replies else 201
            self.send_response(status)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "operation": "source_files.stage",
                        "idempotency_key": key,
                        "detail": {"code": "inbox_full"},
                    }
                ).encode()
            )

    with HTTPServer(("127.0.0.1", 0), Receive) as server:
        certificate = None
        if getattr(request, "param", None) == "tls":
            certificate = tmp_path / "lab.pem"
            key = tmp_path / "lab.key"
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-days",
                    "1",
                    "-subj",
                    "/CN=localhost",
                    "-addext",
                    "subjectAltName=IP:127.0.0.1",
                    "-addext",
                    "keyUsage=critical,digitalSignature,keyCertSign",
                    "-keyout",
                    str(key),
                    "-out",
                    str(certificate),
                ],
                check=True,
                capture_output=True,
            )
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            scheme = "https" if certificate else "http"
            url = f"{scheme}://127.0.0.1:{server.server_port}"
            yield (
                Watcher(url, folder, token, interval=1, certificate=certificate),
                attempts,
                replies,
            )
        finally:
            server.shutdown()
            thread.join()


def _sample(watcher, tick, wall, name="export.csv"):
    (watcher.folder / name).write_text(f"Time (h),pH\n{tick},7\n")
    watcher.poll(tick, wall)
    watcher.poll(tick + 1, wall + 1)


def test_clock_correction_does_not_delay_sampling_or_quiet_time(receiver):
    watcher, attempts, _ = receiver
    _sample(watcher, 1, 86400)
    watcher = Watcher(watcher.server, watcher.folder, watcher.token, interval=1)
    _sample(watcher, 3, 3)
    assert len(attempts) == 2
    watcher = Watcher(watcher.server, watcher.folder, watcher.token)
    (watcher.folder / "export.csv").write_text("Time (h),pH\n25,7\n")
    for tick in range(10, 200, 10):
        watcher.poll(tick, tick - 5 * (tick // 60))
    assert len(attempts) == 3


def test_failed_queue_commit_uses_backoff_and_replays_the_same_receipt(receiver, capsys):
    watcher, attempts, _ = receiver
    watcher.poll(1, 1)
    with closing(sqlite3.connect(watcher.queue)) as db:
        db.execute(
            "CREATE TRIGGER full BEFORE DELETE ON pending BEGIN SELECT RAISE(ABORT,'disk full'); END"
        )
        _sample(watcher, 2, 2)
        assert "free space" in capsys.readouterr().out
        db.execute("DROP TRIGGER full")
        watcher.poll(32, 86400)
        assert len(attempts) == 1
        watcher.poll(33, 1)
        watcher.poll(34, 2)
        assert attempts == [attempts[0]] * 2


def test_outage_backlog_drains_together_after_inbox_frees_up(receiver, capsys):
    watcher, attempts, replies = receiver
    replies.extend([409, 409, 409])
    for tick in (1, 61, 121):
        _sample(watcher, tick, tick)
    assert "Inbox is full. Review files in fermPlot." in capsys.readouterr().out
    watcher.poll(300, 300)
    assert len(attempts) == 6
    assert len(set(attempts)) == 3


def test_non_unicode_log_does_not_block_the_next_file(receiver):
    watcher, attempts, _ = receiver
    with io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as log, redirect_stdout(log):
        _sample(watcher, 1, 1, "β-lactamase.csv")
        _sample(watcher, 3, 3, "next.csv")
        assert len(set(attempts)) == len(attempts) == 2
        log.flush()
        assert b"Sent ?-lactamase.csv" in log.buffer.getvalue()


def test_root_refused_and_invalid_file_reported_once(receiver, capsys):
    watcher, attempts, replies = receiver
    with pytest.raises(ValueError, match="drive root"):
        Watcher(watcher.server, Path(watcher.folder.anchor), watcher.token)
    replies.append(422)
    _sample(watcher, 1, 1)
    watcher.poll(300, 300)
    assert len(attempts) == 1
    assert capsys.readouterr().out.count("Stopped retrying export.csv (HTTP 422)") == 1


@pytest.mark.parametrize("receiver", ["tls"], indirect=True)
def test_private_certificate_is_required_and_sufficient(receiver, capsys):
    watcher, attempts, _ = receiver
    untrusted = Watcher(watcher.server, watcher.folder, watcher.token, interval=1)
    _sample(untrusted, 1, 1)
    assert not attempts and "certificate" in capsys.readouterr().out
    watcher.poll(5, 5)
    assert len(attempts) == 1
