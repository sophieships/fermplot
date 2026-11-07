"""Run the report export worker containment suite in a disposable export image.

The suite needs the dedicated export image (Node, the bundled renderer, Chromium, fonts)
under the seccomp profile, memory ceiling and private temp volume the deployment gives the
worker, so it runs here and never in the backend image or natively. Each invocation owns a
UUID-named image and container; database work uses the explicitly guarded test target.
The profile allows unprivileged namespaces, so the Linux test of the host PID namespace
proof runs here too, and fails rather than skips without one.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from app.db.response_containment import (
    _docker, _drop_owned_database, _interrupt, container_config,
)
from app.db.test_database import (
    TestDatabaseSafetyError,
    create_test_database,
    derive_worker_database_configs,
    run_guarded,
    validate_test_database_environment,
)
from app.workers.process_identity import require_linux_pidfd

TEMP_ROOT = Path("/tmp/fermplot-export")
RENDER_ROOT = Path("/opt/fermplot-export")
MEMORY_LIMIT = "1g"
TEMP_SIZE = "256m"
TEST_MODULE = "tests/test_export_containment.py"
PID_NAMESPACE_MODULE = "tests/test_pid_namespace_release_linux.py"


def run_container(environ: Mapping[str, str]) -> int:
    """Build and run one isolated export container, then remove only its resources."""
    original = validate_test_database_environment(environ)
    run_id = uuid4().hex[:12]
    owned = original.for_sibling_database(
        f"{original.target.database}_containment_{run_id}"
    )
    owned = validate_test_database_environment(owned.child_environment(environ))
    derive_worker_database_configs(owned, "gw0")
    translated = container_config(owned, environ)
    repo = Path(__file__).resolve().parents[3]
    image = f"fermplot-export:containment-{run_id}"
    container = f"fermplot-export-containment-{run_id}"
    label = f"fermplot.export-containment.run={run_id}"
    previous = signal.signal(signal.SIGTERM, _interrupt)
    try:
        with ExitStack() as cleanup:
            _docker(
                "build", "--target", "development", "--label", label, "-t", image,
                "-f", str(repo / "docker/export/Dockerfile"), str(repo),
            )
            cleanup.callback(_docker, "image", "rm", image)
            if not create_test_database(owned):
                raise TestDatabaseSafetyError(
                    "Containment database already exists; refusing to adopt or reset it"
                )
            cleanup.callback(_drop_owned_database, owned)
            _docker(
                "create", "--name", container, "--label", label, "--init",
                "--security-opt", f"seccomp={repo / 'docker/export/seccomp.json'}",
                "--memory", MEMORY_LIMIT, "--memory-swap", MEMORY_LIMIT,
                "--tmpfs", f"{TEMP_ROOT}:rw,nosuid,nodev,size={TEMP_SIZE},mode=1777",
                "--add-host", "host.docker.internal:host-gateway",
                "--mount", f"type=bind,source={repo / 'backend/tests'},target=/app/tests,readonly",
                "--mount",
                f"type=bind,source={repo / 'docs/contracts/fixtures'},"
                "target=/docs/contracts/fixtures,readonly",
                "-e", "TEST_DATABASE_URL", "-e", "TEST_MIGRATION_DATABASE_URL",
                "-e", "ENV=development", "-e", "AUTH_MODE=disabled",
                "-e", "WORKSPACE_MODE=disabled",
                "-e", "RATE_LIMIT_UPLOAD=100/minute", "-e", "RATE_LIMIT_VERIFY=100/minute",
                image, "python", "-m", "app.db.export_containment", "--inside",
                environ=translated.child_environment(environ),
            )
            cleanup.callback(_docker, "rm", "-f", container)
            print(
                f"Export containment run {run_id}: database={owned.target.database}, "
                f"container={container}", flush=True,
            )
            return subprocess.run(
                ["docker", "start", "--attach", container], check=False
            ).returncode
    finally:
        signal.signal(signal.SIGTERM, previous)


def run_inside() -> int:
    """Verify the export image's prerequisites and execute the guarded containment suite."""
    config = validate_test_database_environment()
    require_linux_pidfd()
    for path in (RENDER_ROOT / "render.js", RENDER_ROOT / "build.json", Path("/usr/bin/chromium")):
        if not path.exists():
            raise RuntimeError(f"Export containment requires {path} in the export image")
    with tempfile.TemporaryFile(dir=TEMP_ROOT):
        pass
    if TEMP_ROOT.stat().st_dev == Path("/").stat().st_dev:
        raise RuntimeError("The export temp directory must be its own private volume")
    print(
        f"Export containment prerequisites: uid={os.getuid()}, renderer present, "
        f"private temp device {TEMP_ROOT.stat().st_dev}", flush=True,
    )
    return run_guarded(
        [
            sys.executable, "-m", "pytest", "-n", "1", "--durations=0",
            TEST_MODULE, PID_NAMESPACE_MODULE, "-m", "integration",
        ],
        config,
        environ={**os.environ, "PID_NAMESPACE_REQUIRED": "1"},
    )


def main() -> int:
    """Run the host launcher or the fixed in-container test entrypoint."""
    if sys.argv[1:] == ["--inside"]:
        return run_inside()
    if sys.argv[1:]:
        raise SystemExit("usage: python -m app.db.export_containment [--inside]")
    return run_container(os.environ)


if __name__ == "__main__":
    raise SystemExit(main())
