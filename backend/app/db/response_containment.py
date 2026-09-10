"""Run Linux response containment in disposable, invocation-owned resources."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from sqlalchemy.engine import make_url

from app.db.test_database import (
    TestDatabaseConfig,
    TestDatabaseSafetyError,
    create_test_database,
    derive_worker_database_configs,
    drop_disposable_databases,
    prune_sibling_databases,
    run_guarded,
    validate_test_database_environment,
)

UPLOAD_ROOT = Path("/app/storage/uploads")
OTHER_DEVICE_ROOT = Path("/run/fermplot-containment")


def container_config(
    config: TestDatabaseConfig, environ: Mapping[str, str]
) -> TestDatabaseConfig:
    """Translate loopback routing while preserving both roles and URL queries."""
    values = config.child_environment(environ)
    for name in ("TEST_DATABASE_URL", "TEST_MIGRATION_DATABASE_URL"):
        url = make_url(values[name])
        if url.host in {"localhost", "127.0.0.1", "::1"}:
            url = url.set(host="host.docker.internal")
        values[name] = url.render_as_string(hide_password=False)
    return validate_test_database_environment(values)


def _docker(*args: str, environ: Mapping[str, str] | None = None) -> None:
    subprocess.run(["docker", *args], env=environ, check=True)


def _drop_owned_database(config: TestDatabaseConfig) -> None:
    prune_sibling_databases(config)
    drop_disposable_databases(config, [config.target.database])


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def run_container(environ: Mapping[str, str]) -> int:
    """Build and run one isolated container, then remove only its resources."""
    original = validate_test_database_environment(environ)
    run_id = uuid4().hex[:12]
    owned = original.for_sibling_database(
        f"{original.target.database}_containment_{run_id}"
    )
    owned = validate_test_database_environment(owned.child_environment(environ))
    derive_worker_database_configs(owned, "gw0")
    translated = container_config(owned, environ)
    backend = Path(__file__).resolve().parents[2]
    image = f"fermplot-backend:containment-{run_id}"
    container = f"fermplot-containment-{run_id}"
    volume = f"fermplot-containment-uploads-{run_id}"
    label = f"fermplot.containment.run={run_id}"
    previous = signal.signal(signal.SIGTERM, _interrupt)
    try:
        with ExitStack() as cleanup:
            _docker(
                "build", "--target", "development", "--label", label,
                "-t", image, "-f", str(backend.parent / "docker/backend/Dockerfile"),
                str(backend),
            )
            cleanup.callback(_docker, "image", "rm", image)
            if not create_test_database(owned):
                raise TestDatabaseSafetyError(
                    "Containment database already exists; refusing to adopt or reset it"
                )
            cleanup.callback(_drop_owned_database, owned)
            _docker("volume", "create", "--label", label, volume)
            cleanup.callback(_docker, "volume", "rm", volume)
            _docker(
                "create", "--name", container, "--label", label, "--init",
                "--add-host", "host.docker.internal:host-gateway",
                "--mount", f"type=volume,source={volume},target={UPLOAD_ROOT}",
                "--mount", f"type=bind,source={backend / 'tests'},target=/app/tests,readonly",
                "--tmpfs", f"{OTHER_DEVICE_ROOT}:rw,nosuid,nodev,noexec,size=16m,mode=1777",
                "-e", "TEST_DATABASE_URL", "-e", "TEST_MIGRATION_DATABASE_URL",
                "-e", "ENV=development", "-e", "AUTH_MODE=disabled",
                "-e", "WORKSPACE_MODE=disabled",
                "-e", "RATE_LIMIT_UPLOAD=100/minute",
                "-e", "RATE_LIMIT_VERIFY=100/minute",
                image, "python", "-m", "app.db.response_containment", "--inside",
                environ=translated.child_environment(environ),
            )
            cleanup.callback(_docker, "rm", "-f", container)
            print(
                f"Containment run {run_id}: database={owned.target.database}, "
                f"container={container}, volume={volume}", flush=True,
            )
            return subprocess.run(
                ["docker", "start", "--attach", container], check=False
            ).returncode
    finally:
        signal.signal(signal.SIGTERM, previous)


def containment_modules() -> list[str]:
    """Return every test module that marks a containment case, newest discovery each run.

    Selecting the whole tests directory would import modules that read repository files
    absent from the image, and a hardcoded list silently drops new suites. The marker in
    the source is the single thing that decides, so adding a marked module is enough.
    """
    root = Path(__file__).resolve().parents[2] / "tests"
    return sorted(
        str(path.relative_to(root.parent))
        for path in root.glob("test_*.py")
        if "pytest.mark.containment" in path.read_text()
    )


def run_inside() -> int:
    """Verify real Linux prerequisites and execute the guarded containment suite."""
    from app.workers.process_identity import require_linux_pidfd

    config = validate_test_database_environment()
    require_linux_pidfd()
    if shutil.which("pgrep") is None:
        raise RuntimeError("Containment requires pgrep in the development image")
    with tempfile.TemporaryFile(dir=UPLOAD_ROOT):
        pass
    with tempfile.TemporaryFile(dir=OTHER_DEVICE_ROOT):
        pass
    upload_device = UPLOAD_ROOT.stat().st_dev
    other_device = OTHER_DEVICE_ROOT.stat().st_dev
    if upload_device == other_device:
        raise RuntimeError("Containment volume and tmpfs must be distinct devices")
    print(
        f"Linux containment prerequisites: uid={os.getuid()}, pgrep=available, "
        f"uploads writable, devices={upload_device}/{other_device}", flush=True,
    )
    modules = containment_modules()
    if not modules:
        raise RuntimeError("No test module carries the containment marker")
    print(f"Containment modules: {', '.join(modules)}", flush=True)
    return run_guarded(
        [
            sys.executable, "-m", "pytest", "-n", "1", "--durations=0",
            *modules, "-m", "integration and containment",
        ],
        config,
    )


def main() -> int:
    """Run the host launcher or the fixed in-container test entrypoint."""
    if sys.argv[1:] == ["--inside"]:
        return run_inside()
    if sys.argv[1:]:
        raise SystemExit("usage: python -m app.db.response_containment [--inside]")
    return run_container(os.environ)


if __name__ == "__main__":
    raise SystemExit(main())
