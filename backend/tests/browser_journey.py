"""Prepare the disposable stack and drive browser fixtures through the upload API."""

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from app.db.bootstrap_admin import bootstrap_admin
from app.db.seed_demo_corpus import DemoSeedApi, UrllibTransport, select_workspace
from app.db.test_database import apply_test_database_environment, run_forwarding_signals


def run() -> int:
    """Migrate, bootstrap both workspaces, and run Playwright and the worker."""
    apply_test_database_environment()
    subprocess.run(["make", "--no-print-directory", "-C", "..", "test-db-migrate"], check=True)
    from app.db.database import SessionLocal
    from app.db.seeds.runner import seed_metrics
    from tests.unit_resolution_support import adopt_default_units

    with SessionLocal() as db:
        seed_metrics(db)
    adopt_default_units({"product_concentration": "g/L", "temperature": "C"})
    password = secrets.token_urlsafe(32)
    for index, workspace in enumerate(("browser-journey", "browser-journey-other")):
        with SessionLocal() as db:
            bootstrap_admin(
                db,
                email=f"{workspace}@example.test",
                password_provider=lambda: password,
                display_name=workspace,
                workspace_slug=workspace,
                workspace_name=workspace,
                force_add=index > 0,
            )

    with socket.socket() as frontend, socket.socket() as backend:
        frontend.bind(("127.0.0.1", 0))
        backend.bind(("127.0.0.1", 0))
        frontend_port = str(frontend.getsockname()[1])
        backend_port = str(backend.getsockname()[1])
    frontend_origin = f"http://127.0.0.1:{frontend_port}"

    with TemporaryDirectory(prefix="fermplot-browser-") as scratch:
        env = dict(
            os.environ,
            AUTH_MODE="jwt",
            JWT_SECRET=secrets.token_urlsafe(48),
            ENV="development",
            ALLOWED_ORIGINS=frontend_origin,
            DOCKER_ENV="false",
            EMAIL_BACKEND="console",
            RATE_LIMIT_UPLOAD="100/minute",
            UPLOAD_STORAGE_DIR=str(Path(scratch).resolve() / "uploads"),
            BROWSER_JOURNEY_PASSWORD=password,
            BROWSER_FRONTEND_PORT=frontend_port,
            BROWSER_FRONTEND_ORIGIN=frontend_origin,
            BROWSER_BACKEND_PORT=backend_port,
            BACKEND_URL=f"http://127.0.0.1:{backend_port}",
        )
        with subprocess.Popen([sys.executable, "-m", "app.workers"], env=env) as worker:
            try:
                return run_playwright(
                    ["node", "node_modules/@playwright/test/cli.js", "test"],
                    cwd=Path(__file__).resolve().parents[2] / "frontend",
                    env=env,
                )
            finally:
                worker.terminate()


def run_playwright(
    command: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None
) -> int:
    """Run the Playwright runner so that SIGINT or SIGTERM stops its web servers."""
    # The runner stops its detached web servers only on SIGINT; a SIGTERM sent to its process
    # group would kill it and leave them running, so it gets its own session.
    return run_forwarding_signals(
        command,
        translate={signal.SIGTERM: signal.SIGINT},
        cwd=cwd,
        env=env,
        start_new_session=True,
    )


def upload(workspace: str, filenames: list[str]) -> None:
    """Create fresh runs in the requested workspace and print their identities as JSON."""
    from tests.upload_fixtures import PLAIN_CSV

    api = DemoSeedApi(os.environ["BACKEND_URL"], UrllibTransport())
    email = f"{workspace}@example.test"
    workspaces = api.login(email, os.environ["BROWSER_JOURNEY_PASSWORD"])
    workspace_id = select_workspace(workspaces, workspace)
    sources = [Path(filename).read_bytes() for filename in filenames] or [PLAIN_CSV]
    runs = []
    with TemporaryDirectory() as directory:
        for contents in sources:
            run_name = f"browser-run-{uuid4().hex}"
            path = Path(directory) / f"{run_name}.csv"
            path.write_bytes(contents)
            response = api.upload(workspace_id, path, str(uuid4()))
            if response.status != 202:
                raise RuntimeError(
                    f"Run upload returned HTTP {response.status}: {response.detail()}"
                )
            runs.append({"id": response.json()["run_id"], "name": run_name})
    print(json.dumps(runs))


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["run"]:
            raise SystemExit(run())
        case ["upload", workspace, *filenames]:
            upload(workspace, filenames)
        case _:
            raise SystemExit("Expected 'run' or 'upload <workspace> [csv ...]'.")
