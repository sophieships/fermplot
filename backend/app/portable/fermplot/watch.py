"""Send stable instrument exports to the workspace inbox."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import ssl
import stat
import sys
import time
from contextlib import closing, suppress
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from ._digests import load_digests

MAX_BYTES = 50 * 1024 * 1024
QUIET_SECONDS = 180
EXTENSIONS = {".csv", ".tsv", ".txt", ".xlsx"}
ROOT_ERROR = "Choose a named export folder. A drive root has no folder name."
LOCAL_ERROR = "Cannot save the upload queue. Check free space and permissions on this PC."


def _say(message: str) -> None:
    encoding = sys.stdout.encoding or "utf-8"
    with suppress(OSError):
        print(message.encode(encoding, errors="replace").decode(encoding), flush=True)


def _open_export(path: str, flags: int) -> int:
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        # No sharing and OPEN_EXISTING: an open writer must close before we can read.
        create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
        create.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create.restype = wintypes.HANDLE
        handle = create(path, 0x80000000, 0, None, 3, 0x00200000, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    import fcntl

    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        fcntl.lockf(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise
    return fd


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _snapshot(path: Path, expected: tuple[int, ...]) -> bytes | None:
    with open(path, "rb", opener=_open_export) as stream:
        if _stamp(os.fstat(stream.fileno())) != expected:
            return None
        data = stream.read(expected[2] + 1)
        if len(data) != expected[2] or _stamp(os.fstat(stream.fileno())) != expected:
            return None
    return data if _stamp(path.lstat()) == expected else None


def _server(value: str) -> str:
    parsed = urlsplit(value)
    if (
        not bool(parsed.hostname)
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or not (
            parsed.scheme == "https"
            or (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1"))
        )
    ):
        raise ValueError("Enter the HTTPS address of fermPlot without a path.")
    return f"{parsed.scheme}://{parsed.netloc.lower()}"


def _token(path: Path) -> tuple[str, str]:
    try:
        with path.open(encoding="utf-8-sig") as source:
            workspace, secret = source.read(128).strip().split(".")
        if re.fullmatch(r"fp_[A-Za-z0-9_-]{43}", secret):
            return str(UUID(workspace)), secret
    except (ValueError, OSError):
        pass
    raise ValueError("Check the token file. Paste the full folder upload token and save it.")


def _post(
    server: str,
    workspace: str,
    secret: str,
    folder: str,
    name: str,
    key: str,
    data: bytes,
    path_id: str,
    version: int,
    certificate: Path | None,
) -> int:
    boundary = uuid4().hex
    prefix = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="folder"\r\n\r\n{folder}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="watch_path"\r\n\r\n{path_id}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="version"\r\n\r\n{version}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode()
    end = f"\r\n--{boundary}--\r\n".encode()
    url = urlsplit(server)
    client: HTTPConnection
    if url.scheme == "https":
        try:
            context = ssl.create_default_context(cafile=certificate)
        except OSError as exc:
            raise ValueError("Cannot load the server certificate. Check the PEM file.") from exc
        client = HTTPSConnection(url.netloc, timeout=60, context=context)
    else:
        client = HTTPConnection(url.netloc, timeout=60)
    with closing(client):
        client.request(
            "POST",
            "/api/source-files",
            (prefix, data, end),
            headers={
                "Authorization": f"Bearer {secret}",
                "X-Workspace-ID": workspace,
                "Idempotency-Key": key,
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(prefix) + len(data) + len(end)),
            },
        )
        response = client.getresponse()
        if response.status == 201:
            receipt = json.loads(response.read(8192))
            if (
                not isinstance(receipt, dict)
                or receipt.get("idempotency_key") != key
                or receipt.get("operation") != "source_files.stage"
            ):
                raise ValueError("The server did not confirm the upload. Check its address.")
        if response.status == 409:
            body = json.loads(response.read(8192))
            detail = body.get("detail") if isinstance(body, dict) else None
            if isinstance(detail, dict) and detail.get("code") == "inbox_full":
                raise ValueError("Inbox is full. Review files in fermPlot.")
        return response.status


def _problem(status: int) -> str:
    if status in (401, 403):
        return "Token expired, revoked or denied. Replace the token file for this workspace."
    if status in (409, 507):
        return "Server cannot store the file. Ask the administrator to check free space."
    if status == 429:
        return "Upload limit reached. Waiting before sending more files."
    if status == 413:
        return "Too large. Split the export and save the smaller files."
    if status in (415, 422):
        return "Server rejected the file format, name or folder name. Save a corrected export."
    if status < 500:
        return "Check the fermPlot address and workspace access."
    return "Server unavailable. Ask the administrator to check the service and disk space."


def _refused(name: str, status: int) -> None:
    _say(f"Stopped retrying {name} (HTTP {status}). {_problem(status)}")


class Watcher:
    """Keep each observed version and its retry key together until the server confirms it."""

    def __init__(
        self,
        server: str,
        folder: Path,
        token: Path,
        interval: int | None = None,
        certificate: Path | None = None,
    ) -> None:
        self.server = _server(server)
        self.folder = folder.resolve()
        if not self.folder.name:
            raise ValueError(ROOT_ERROR)
        self.certificate = certificate
        self.token = token.absolute()
        state = (Path.home() / ".fermplot" / "watch").resolve()
        if state.is_relative_to(self.folder) or token.resolve().is_relative_to(self.folder):
            raise ValueError("Choose a dedicated export folder and keep the token outside it.")
        self.workspace, _ = _token(token)
        self.interval = 60 * interval if interval is not None else 0
        self.poll_seconds = 1 if self.interval else 10
        self.seen: dict[str, tuple[tuple[int, ...], float]] = {}
        self.saved: dict[str, tuple[int, ...]] = {}
        self.last_poll_end: float | None = None
        self.wall = 0.0
        self.retry_at = 0.0
        self.delay = 30
        self.digest = load_digests().sha256_hex
        identity = self.digest("\0".join([self.server, self.workspace, str(self.folder)]).encode())
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.queue = state / f"{identity}.sqlite3"

    def _save(self, db: sqlite3.Connection, path: Path, stamp: tuple[int, ...]) -> None:
        if (
            self.interval
            and db.execute(
                "SELECT 1 FROM latest WHERE name=? AND sampled > ? AND sampled <= ?",
                (path.name, self.wall - self.interval, self.wall),
            ).fetchone()
        ):
            return
        data = _snapshot(path, stamp)
        if data is None:
            return
        digest = self.digest(data)
        with db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT digest FROM latest WHERE name=?", (path.name,)).fetchone()
            if last != (digest,):
                db.execute(
                    "INSERT INTO latest(name, digest, path_id, sampled) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(name) DO UPDATE SET digest=excluded.digest, "
                    "sampled=excluded.sampled",
                    (path.name, digest, str(uuid4()), self.wall),
                )
                db.execute("INSERT INTO pending VALUES (?, ?, ?)", (str(uuid4()), path.name, data))
        self.saved[path.name] = stamp
        if last != (digest,):
            _say(f"Waiting to send {path.name}")

    def _scan(self, db: sqlite3.Connection, now: float) -> None:
        previous = self.seen
        if self.last_poll_end is None or not 0 < now - self.last_poll_end <= 3 * self.poll_seconds:
            previous = {}
            self.saved.clear()
        self.seen = {}
        if self.folder.resolve() != self.folder or self.token.resolve().is_relative_to(self.folder):
            raise ValueError("Check the export folder and keep the token outside it.")
        for path in self.folder.iterdir():
            if path.name.startswith((".", "~")) or path.suffix.lower() not in EXTENSIONS:
                continue
            if not path.name.isprintable() or '"' in path.name or "\\" in path.name:
                _say("Skipped an unsafe file name. Save with a simple name.")
                continue
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
                    continue
                stamp = _stamp(info)
                prior, since = previous.get(path.name, ((), now))
                if prior != stamp:
                    self.saved.pop(path.name, None)
                    since = now
                self.seen[path.name] = (stamp, since)
                quiet = self.poll_seconds if self.interval else QUIET_SECONDS
                if now - since < quiet or self.saved.get(path.name) == stamp:
                    continue
                if info.st_size > MAX_BYTES:
                    _say(f"{path.name}: {_problem(413)}")
                    continue
                self._save(db, path, stamp)
            except sqlite3.Error:
                _say(f"{path.name}: {LOCAL_ERROR} Will retry.")
            except OSError:
                _say(f"{path.name} is locked or unreadable. Will check again.")

    def _send(self, db: sqlite3.Connection) -> None:
        workspace, secret = _token(self.token)
        if workspace != self.workspace:
            raise ValueError(
                "Wrong workspace. Replace the token with one for the original workspace."
            )
        while row := db.execute(
            "SELECT key, name, data, path_id, version + 1 FROM pending JOIN latest USING(name) "
            "ORDER BY pending.rowid LIMIT 1"
        ).fetchone():
            key, name, data, path_id, version = row
            status = _post(
                self.server,
                workspace,
                secret,
                self.folder.name,
                name,
                key,
                data,
                path_id,
                version,
                self.certificate,
            )
            if status not in (201, 413, 415, 422):
                raise ValueError(f"{name}: {_problem(status)}")
            with db:
                if not db.execute("DELETE FROM pending WHERE key=?", (key,)).rowcount:
                    continue
                if status == 201:
                    db.execute(
                        "UPDATE latest SET version=max(version, ?) WHERE name=?", (version, name)
                    )
                    db.execute("DELETE FROM refused WHERE name=?", (name,))
                else:
                    db.execute("INSERT OR REPLACE INTO refused VALUES (?, ?)", (name, status))
            if status == 201:
                self.delay = 30
                _say(f"Sent {name} to Inbox")
            else:
                _refused(name, status)

    def poll(self, now: float, wall: float) -> None:
        """Rescan after every wake and retry the oldest unconfirmed copy first."""
        started = time.monotonic()
        self.wall = wall
        self._poll(now)
        # A slow network directory or upload is active work, not a gap between polls.
        self.last_poll_end = now + (time.monotonic() - started)

    def _poll(self, now: float) -> None:
        with closing(sqlite3.connect(self.queue)) as db:
            db.execute("PRAGMA secure_delete=FAST")
            db.execute(
                "CREATE TABLE IF NOT EXISTS latest(name TEXT PRIMARY KEY, digest TEXT, "
                "path_id TEXT, version INTEGER DEFAULT 0, sampled REAL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS pending(key TEXT PRIMARY KEY, name TEXT, data BLOB)"
            )
            if self.last_poll_end is None:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS refused(name TEXT PRIMARY KEY, status INTEGER)"
                )
                for name, status in db.execute("SELECT name, status FROM refused"):
                    _refused(name, status)
            try:
                self._scan(db, now)
            except OSError:
                _say("Cannot read exports. Check the drive and folder permissions. Will retry.")
            if now < self.retry_at:
                return
            try:
                self._send(db)
            except sqlite3.Error:
                _say(LOCAL_ERROR)
            except ssl.SSLCertVerificationError:
                _say("Cannot verify the server certificate. Ask the administrator to check HTTPS.")
            except (OSError, HTTPException, json.JSONDecodeError):
                _say("No confirmation from fermPlot. Check the network and server address.")
            except ValueError as error:
                _say(str(error))
            else:
                self.delay = 30
                self.retry_at = 0
                return
            _say(f"Will retry in {self.delay} seconds.")
            self.retry_at = now + self.delay
            self.delay = min(self.delay * 2, 300)


def arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--interval",
        type=int,
        metavar="MINUTES",
        help="Sample a growing file at most once per interval (default: wait for 3 quiet minutes)",
    )
    parser.add_argument("--certificate", type=Path, help="Trusted private server certificate (PEM)")
    parser.add_argument("server", help="HTTPS address of fermPlot")
    parser.add_argument("folder", type=Path, help="Folder containing exports")
    parser.add_argument("--token-file", required=True, type=Path, help="Private folder token file")


def run(args: argparse.Namespace) -> None:
    if args.interval is not None and not 1 <= args.interval <= 1440:
        raise SystemExit("Choose an interval of 1 to 1440 minutes.")
    if args.folder.anchor and not args.folder.name:
        raise SystemExit(ROOT_ERROR)
    watcher = None
    try:
        while True:
            try:
                if watcher is None:
                    watcher = Watcher(
                        args.server, args.folder, args.token_file, args.interval, args.certificate
                    )
                    _say(f"Watching {watcher.folder.name}. Press Ctrl+C to stop.")
                watcher.poll(time.monotonic(), time.time())
            except (OSError, sqlite3.Error):
                _say(LOCAL_ERROR + " Will retry.")
            except ValueError as error:
                _say(str(error) + " Will retry.")
            time.sleep(watcher.poll_seconds if watcher else 10)
    except KeyboardInterrupt:
        _say("Stopped. Pending files will resume next time.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    run(parser.parse_args())
