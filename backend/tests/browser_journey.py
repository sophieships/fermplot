"""Prepare the disposable stack and drive browser fixtures through the upload API."""

import json
import os
import secrets
import signal
import socket
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from app.db.bootstrap_admin import bootstrap_admin
from app.db.seed_demo_corpus import DemoSeedApi, UrllibTransport, select_workspace
from app.db.test_database import apply_test_database_environment
from app.db.test_processes import Shutdown, handle_shutdown, reap_detached_children


def run() -> int:
    """Migrate, bootstrap both workspaces, and run Playwright and the worker."""
    with (
        handle_shutdown() as shutdown,
        TemporaryDirectory(prefix="fermplot-browser-") as scratch,
        reap_detached_children(),
    ):
        returncode = launch(shutdown, Path(scratch), _bootstrap)
    return shutdown.exit_status(returncode)


def launch(
    shutdown: Shutdown,
    scratch: Path,
    bootstrap: Callable[[str], None],
    *,
    config: Path | None = None,
    extra: dict[str, str] | None = None,
) -> int:
    """Migrate a guarded checkout and supervise the worker and browser servers."""
    apply_test_database_environment()
    if returncode := shutdown.run(["make", "--no-print-directory", "-C", "..", "test-db-migrate"]):
        return returncode
    password = secrets.token_urlsafe(32)
    bootstrap(password)
    if shutdown.signum is not None:
        return shutdown.exit_status(0)

    with socket.socket() as frontend, socket.socket() as backend:
        frontend.bind(("127.0.0.1", 0))
        backend.bind(("127.0.0.1", 0))
        frontend_port = str(frontend.getsockname()[1])
        backend_port = str(backend.getsockname()[1])
    frontend_origin = f"http://127.0.0.1:{frontend_port}"

    env = dict(
        os.environ,
        AUTH_MODE="jwt",
        JWT_SECRET=secrets.token_urlsafe(48),
        ENV="development",
        ALLOWED_ORIGINS=frontend_origin,
        DOCKER_ENV="false",
        EMAIL_BACKEND="console",
        FEATURE_ARTIFACTS_ENABLED="true",
        FEATURE_REPORTS_ENABLED="true",
        RATE_LIMIT_UPLOAD="100/minute",
        UPLOAD_STORAGE_DIR=str(scratch.resolve() / "uploads"),
        BROWSER_JOURNEY_PASSWORD=password,
        BROWSER_FRONTEND_PORT=frontend_port,
        BROWSER_FRONTEND_ORIGIN=frontend_origin,
        BROWSER_BACKEND_PORT=backend_port,
        BACKEND_URL=f"http://127.0.0.1:{backend_port}",
    )
    if extra:
        env.update(extra)
    with shutdown.background([sys.executable, "-m", "app.workers"], env=env):
        return playwright(shutdown, env, config)


def playwright(shutdown: Shutdown, env: dict[str, str], config: Path | None) -> int:
    # Only SIGINT asks Playwright to tear down its detached web servers.
    args = ["--config", str(config)] if config else []
    return shutdown.run(
        ["node", "node_modules/@playwright/test/cli.js", "test", *args],
        cwd=Path(__file__).resolve().parents[2] / "frontend",
        env=env,
        grace=12,
        interrupt=signal.SIGINT,
        group_signals=(),
    )


def _bootstrap(password: str) -> None:
    seed_workspaces(
        password,
        ("browser-journey", "browser-journey-other"),
        None,
    )


def seed_workspaces(password: str, workspaces: Sequence[str], units: dict[str, str] | None) -> None:
    from app.db.database import SessionLocal
    from app.db.seeds.runner import seed_metrics
    from app.models.domain import Unit
    from tests.unit_resolution_support import adopt_default_units

    with SessionLocal() as db:
        seed_metrics(db, install=units is None)
        symbols = {u.symbol for u in db.query(Unit)} if units else set()
    if units is not None:
        adopt_default_units({code: unit for code, unit in units.items() if unit in symbols})
    for index, workspace in enumerate(workspaces):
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
