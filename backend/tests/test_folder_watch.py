"""A local instrument folder through HTTP to the real workspace staging endpoint."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from app.portable.fermplot.watch import Watcher
from app.services import profile_library
from tests.delegated_fixtures import HUMAN, SANDBOX, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.profile_library_fixtures import CHIBIO


@pytest.mark.integration
def test_watch_resumes_the_original_bytes_and_receipt_after_a_lost_reply(
    delegated, tmp_path, monkeypatch, capsys
):
    import fcntl

    client, _ = delegated
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    folder = tmp_path / "Controller"
    folder.mkdir()
    export = folder / "vessel.csv"
    token = tmp_path / "token"
    secret, minted = _mint(client, scopes=["files:stage"], role_ceiling="technician")
    token.write_text(f"{SANDBOX}.{secret}")
    (folder / "link.csv").symlink_to(token)
    (folder / "~writing.csv").write_text("temporary")
    (folder / "Thumbs.db").write_text("temporary")
    (folder / ".DS_Store").write_text("temporary")
    keys = []

    class Forward(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            keys.append(self.headers["Idempotency-Key"])
            if len(keys) == 2:
                self.send_response(507)
                self.end_headers()
                return
            answer = client.post(self.path, headers=dict(self.headers), content=body)
            if len(keys) == 1:
                return
            self.send_response(answer.status_code)
            self.end_headers()
            self.wfile.write(answer.content)

    with HTTPServer(("127.0.0.1", 0), Forward) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            watcher = Watcher(url, folder, token)
            export.write_bytes(b"Time (h),pH\n")
            watcher.poll(10, 10)
            first = b"Time (h),pH\n0,7\n"
            export.write_bytes(first)
            watcher.poll(20, 20)
            with export.open("rb") as writer:
                fcntl.flock(writer, fcntl.LOCK_EX)
                for tick in range(30, 210, 10):
                    watcher.poll(tick, tick)
            for tick in range(300, 480, 10):
                watcher.poll(tick, tick)
            assert not keys
            watcher.poll(480, 480)
            assert len(keys) == 1
            second = b"Time (h),pH\n0,8\n"
            export.write_bytes(second)
            stamp = export.stat().st_mtime_ns
            watcher = Watcher(url, folder, token)
            watcher.poll(490, 490)
            assert keys[0] == keys[1]
            for tick in range(500, 690, 10):
                watcher.poll(tick, tick)
            assert keys == [keys[0], keys[0], keys[0], keys[3]]
            assert keys[0] != keys[3]
            assert export.read_bytes() == second and export.stat().st_mtime_ns == stamp
            assert (folder / "link.csv").is_symlink()
            rows = client.get("/api/source-files?inbox=true", headers=HUMAN).json()["items"]
            assert [row["original_name"] for row in rows] == ["vessel.csv", "vessel.csv"]
            assert [(tmp_path / f"{row['id']}_staged").read_bytes() for row in rows] == [
                second,
                first,
            ]
            export.touch()
            for tick in range(690, 890, 10):
                watcher.poll(tick, tick)
            assert len(keys) == 4

            revoke = client.post(
                f"/api/api-tokens/{minted['credential']['id']}/revoke", headers=HUMAN
            )
            assert revoke.is_success
            layout = profile_library.entry(CHIBIO)
            export.write_bytes((layout.directory / layout.entry.skeleton).read_bytes())
            watcher = Watcher(url, folder, token, interval=1)
            watcher.poll(890, 890)
            watcher.poll(891, 891)
            replacement, _ = _mint(client, scopes=["files:stage"], role_ceiling="technician")
            token.write_text(f"{SANDBOX}.{replacement}")
            watcher.poll(921, 921)
            assert len(keys) == 6 and keys[-1] == keys[-2]
            latest = client.get("/api/source-files?inbox=true", headers=HUMAN).json()["items"]
            assert len(latest) == 3
            assert latest[0]["inbox"]["layout"] == layout.entry.name
            path_id = latest[0]["inbox"]["path_id"]
            for tick in range(922, 981):
                if tick % 3 == 0:
                    export.write_text(f"Time (h),pH\n{tick},7\n")
                watcher.poll(tick, tick)
            assert len(keys) == 7
            watcher.poll(981, 981)
            assert len(keys) == 7
            linked = client.get(f"/api/source-files?inbox_path={path_id}", headers=HUMAN)
            assert [row["inbox"]["version"] for row in linked.json()["items"]] == [4, 3, 2, 1]
            output = capsys.readouterr().out
            assert "revoked" in output and replacement not in output
            assert "free space" in output and "Sent vessel.csv" in output and secret not in output
        finally:
            server.shutdown()
            thread.join()
