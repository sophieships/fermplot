"""Run the local open-a-run pilot on its own temporary PostgreSQL server."""

import json
import os
import platform
import secrets
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.db.test_database import run_guarded, validate_test_database_environment
from app.db.test_processes import handle_shutdown

FRONTEND = Path("../frontend")
RESULT = FRONTEND / "open-run-results/pilot.json"


def main() -> int:
    started = perf_counter()
    if any(
        (FRONTEND / name).exists()
        for name in (".env", ".env.local", ".env.production", ".env.production.local")
    ):
        raise SystemExit("Use a clean checkout without frontend environment files")
    keys = ("HOME", "PATH", "TMPDIR", "PLAYWRIGHT_BROWSERS_PATH", "XDG_CACHE_HOME")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env.update(
        LC_ALL="C", FERMPLOT_OPEN_RUN_PILOT="1", FERMPLOT_OPEN_RUN_DELAY_MS="300", UV_NO_SYNC="1"
    )
    pg = Path(subprocess.check_output(["pg_config", "--bindir"], text=True, env=env).strip())
    version = subprocess.check_output([pg / "postgres", "--version"], text=True, env=env).strip()
    if not version.startswith("postgres (PostgreSQL) 16."):
        raise SystemExit("Put the PostgreSQL 16 server tools first on PATH")
    with socket.socket() as db:
        db.bind(("127.0.0.1", 0))
        port = db.getsockname()[1]
    password = secrets.token_hex(24)
    url = f"postgresql+psycopg://postgres:{password}@127.0.0.1:{port}/fermplot_test_openrun"
    env.update(TEST_DATABASE_URL=url, TEST_MIGRATION_DATABASE_URL=url)
    config = validate_test_database_environment(env)
    with handle_shutdown() as shutdown, TemporaryDirectory(prefix="fermplot-openrun-") as directory:
        root = Path(directory)
        cluster = root / "cluster"
        secret = root / "password"
        secret.write_text(password)
        subprocess.run(
            [
                pg / "initdb",
                "-D",
                cluster,
                "-U",
                "postgres",
                "--pwfile",
                secret,
                "--auth=scram-sha-256",
                "--locale=C",
                "-E",
                "UTF8",
            ],
            check=True,
            env=env,
        )
        secret.unlink()
        pg_ctl = [pg / "pg_ctl", "-D", cluster, "-w"]
        options = f"-h 127.0.0.1 -p {port} -c unix_socket_directories= -c random_page_cost=1.1"
        try:
            # Let pg_ctl finish startup even when the terminal interrupts the parent.
            subprocess.run(
                [*pg_ctl, "-o", options, "start"], check=True, env=env, start_new_session=True
            )
            if shutdown.signum is not None:
                return shutdown.exit_status(0)
            rc = run_guarded(
                [sys.executable, "-m", "tests.browser_journey", "run"],
                config,
                environ=env,
                reset=True,
            )
        finally:
            server = subprocess.run(
                [*pg_ctl, "status"],
                check=False,
                env=env,
                stdout=subprocess.DEVNULL,
                start_new_session=True,
            )
            if server.returncode == 0:
                subprocess.run(
                    [*pg_ctl, "-m", "fast", "stop"], check=True, env=env, start_new_session=True
                )
            elif server.returncode != 3:  # pg_ctl returns 3 when no server is running.
                server.check_returncode()
    if code := shutdown.exit_status(rc):
        return code
    elapsed = round(perf_counter() - started, 2)
    result = json.loads(RESULT.read_text())
    result.update(
        stack_seconds=elapsed,
        platform=platform.system(),
        architecture=platform.machine(),
        postgres=version,
        commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        dirty=bool(subprocess.check_output(["git", "status", "--porcelain"])),
    )
    RESULT.write_bytes(canonical_bytes(result, ASCII_COMPACT_FINITE) + b"\n")
    print(f"Stack startup through teardown: {elapsed}s. Results: {RESULT.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
