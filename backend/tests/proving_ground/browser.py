"""Run the production browser journey against empty, isolated lab workspaces."""

import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from app.db.test_database import apply_test_database_environment
from app.db.test_processes import handle_shutdown, reap_detached_children
from tests.proving_ground.manifest import LABS, OUTPUT, load

HERE = Path(__file__).resolve().parent


def prepare(labs, password, scratch):
    from app.db.bootstrap_admin import bootstrap_admin
    from app.db.database import SessionLocal
    from app.db.seeds.runner import seed_metrics

    with SessionLocal() as db:
        seed_metrics(db)
    tasks = []
    for index, name in enumerate(labs):
        lab = load(OUTPUT / name)
        slug = f"lab-{index + 1}"
        email = f"{slug}@example.test"
        with SessionLocal() as db:
            bootstrap_admin(
                db,
                email=email,
                password_provider=lambda: password,
                workspace_slug=slug,
                workspace_name=slug,
                display_name=slug,
                force_add=index > 0,
            )
        folder = scratch / slug
        folder.mkdir()
        for file in lab.files:
            shutil.copyfile(OUTPUT / name / "files" / file, folder / file)
        tasks.append(
            dict(
                email=email,
                output=str(OUTPUT / name),
                brief=dict(
                    story=lab.story, job=lab.job, files=[str(folder / file) for file in lab.files]
                ),
            )
        )
    return tasks


def run(shutdown, scratch, names, driver):
    apply_test_database_environment()
    if code := shutdown.run(["make", "--no-print-directory", "-C", "..", "test-db-migrate"]):
        return code
    password = secrets.token_urlsafe(32)
    tasks = prepare(names, password, scratch)
    with socket.socket() as frontend, socket.socket() as backend:
        frontend.bind(("127.0.0.1", 0))
        backend.bind(("127.0.0.1", 0))
        web, api = str(frontend.getsockname()[1]), str(backend.getsockname()[1])
    origin = f"http://127.0.0.1:{web}"
    env = dict(
        os.environ,
        AUTH_MODE="jwt",
        JWT_SECRET=secrets.token_urlsafe(48),
        ENV="development",
        ALLOWED_ORIGINS=origin,
        DOCKER_ENV="false",
        EMAIL_BACKEND="console",
        UPLOAD_STORAGE_DIR=str(scratch / "uploads"),
        RATE_LIMIT_UPLOAD="100/minute",
        BROWSER_JOURNEY_PASSWORD=password,
        BROWSER_FRONTEND_PORT=web,
        BROWSER_FRONTEND_ORIGIN=origin,
        BROWSER_BACKEND_PORT=api,
        BACKEND_URL=f"http://127.0.0.1:{api}",
        LAB_TASKS=json.dumps(tasks),
        LAB_DRIVER=driver.as_uri(),
        LAB_SCRATCH=str(scratch),
    )
    with shutdown.background([sys.executable, "-m", "app.workers"], env=env):
        code = shutdown.run(
            [
                "node",
                "node_modules/@playwright/test/cli.js",
                "test",
                "--config",
                str(HERE / "playwright.config.ts"),
            ],
            cwd=HERE.parents[2] / "frontend",
            env=env,
            grace=12,
            interrupt=signal.SIGINT,
            group_signals=(),
        )
    if code == 0:
        from tests.proving_ground.score import report

        report(OUTPUT, names)
    return code


def main():
    parser = argparse.ArgumentParser()
    labs = [path.parent.name for path in sorted(LABS.glob("*/lab.toml"))]
    parser.add_argument("--lab", choices=labs)
    parser.add_argument("--driver", type=Path, default=HERE / "scripted.mjs")
    args = parser.parse_args()
    with (
        handle_shutdown() as shutdown,
        TemporaryDirectory(prefix="fermplot-labs-") as scratch,
        reap_detached_children(),
    ):
        code = run(
            shutdown,
            Path(scratch).resolve(),
            [args.lab] if args.lab else labs,
            args.driver.resolve(),
        )
    return shutdown.exit_status(code)


if __name__ == "__main__":
    raise SystemExit(main())
