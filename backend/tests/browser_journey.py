"""Prepare the disposable stack and drive browser fixtures through the upload API."""

import json
import os
import secrets
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from app.db.bootstrap_admin import bootstrap_admin
from app.db.seed_demo_corpus import DemoSeedApi, UrllibTransport, select_workspace
from app.db.test_database import apply_test_database_environment


def run() -> int:
    """Migrate, bootstrap both workspaces, and run Playwright with disposable credentials."""
    apply_test_database_environment()
    subprocess.run(["make", "--no-print-directory", "-C", "..", "test-db-migrate"], check=True)
    from app.db.database import SessionLocal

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
        return subprocess.run(
            ["node", "node_modules/@playwright/test/cli.js", "test"],
            cwd=Path(__file__).resolve().parents[2] / "frontend",
            env=dict(
                os.environ,
                AUTH_MODE="jwt",
                JWT_SECRET=secrets.token_urlsafe(48),
                ENV="development",
                ALLOWED_ORIGINS=frontend_origin,
                NEXT_PUBLIC_AUTH_MODE="jwt",
                NEXT_PUBLIC_API_URL="",
                DOCKER_ENV="false",
                EMAIL_BACKEND="console",
                UPLOAD_STORAGE_DIR=str(Path(scratch).resolve() / "uploads"),
                BROWSER_JOURNEY_PASSWORD=password,
                BROWSER_FRONTEND_PORT=frontend_port,
                BROWSER_FRONTEND_ORIGIN=frontend_origin,
                BROWSER_BACKEND_PORT=backend_port,
                BACKEND_URL=f"http://127.0.0.1:{backend_port}",
            ),
            check=False,
        ).returncode


def upload(workspace: str) -> None:
    """Create a fresh run in the requested workspace and print its identity as JSON."""
    from tests.upload_fixtures import PLAIN_CSV

    api = DemoSeedApi(os.environ["BACKEND_URL"], UrllibTransport())
    email = f"{workspace}@example.test"
    workspaces = api.login(email, os.environ["BROWSER_JOURNEY_PASSWORD"])
    workspace_id = select_workspace(workspaces, workspace)
    run_name = f"browser-run-{uuid4().hex}"
    with TemporaryDirectory() as directory:
        path = Path(directory) / f"{run_name}.csv"
        path.write_bytes(PLAIN_CSV)
        response = api.upload(workspace_id, path, str(uuid4()))
    if response.status != 202:
        raise RuntimeError(f"Run upload returned HTTP {response.status}: {response.detail()}")
    print(json.dumps({"id": response.json()["run_id"], "name": run_name}))


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["run"]:
            raise SystemExit(run())
        case ["upload", workspace]:
            upload(workspace)
        case _:
            raise SystemExit("Expected 'run' or 'upload <workspace>'.")
