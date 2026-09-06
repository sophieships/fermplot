#!/usr/bin/env python3
"""Validate the rendered production API and ingestion-worker deployment."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_CONNECTIONS = 100
RESERVED_CONNECTIONS = 20
# Unpooled: watchdog, supervisor, and the child's control plus science connections.
RESPONSE_RUNTIME_CONNECTIONS = 4


def _render_compose(
    compose_command: tuple[str, ...] = ("docker", "compose"),
) -> dict[str, object]:
    # Compose 2.38 validates service env_file paths even when values are not resolved.
    override = """services:
  backend:
    env_file: !reset []
  worker:
    env_file: !reset []
  response-runtime:
    env_file: !reset []
  db:
    env_file: !reset []
"""
    with tempfile.TemporaryDirectory() as temporary_directory:
        override_path = Path(temporary_directory) / "compose-structural-check.yml"
        override_path.write_text(override, encoding="utf-8")
        command = [
            *compose_command,
            "--env-file",
            ".env.prod.example",
            "-f",
            "docker-compose.base.yml",
            "-f",
            "docker-compose.prod.yml",
            "-f",
            str(override_path),
            "config",
            "--no-env-resolution",
            "--format",
            "json",
        ]
        completed = subprocess.run(
            command,
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
    return json.loads(completed.stdout)


def _environment(service: dict[str, object]) -> dict[str, str]:
    environment = service.get("environment")
    if not isinstance(environment, dict):
        raise AssertionError("service environment must render as an object")
    return {str(key): str(value) for key, value in environment.items()}


def _mount_source(service: dict[str, object], target: str) -> str:
    volumes = service.get("volumes")
    if not isinstance(volumes, list):
        raise AssertionError(f"service has no volumes for {target}")
    for volume in volumes:
        if isinstance(volume, dict) and volume.get("target") == target:
            return str(volume.get("source"))
    raise AssertionError(f"service does not mount {target}")


def main() -> int:
    """Render compose and fail when the worker or connection budget drifts."""
    config = _render_compose()
    services = config.get("services")
    if not isinstance(services, dict):
        raise AssertionError("rendered compose has no services")
    backend = services["backend"]
    worker = services["worker"]
    if not isinstance(backend, dict) or not isinstance(worker, dict):
        raise AssertionError("backend and worker services must be objects")

    assert worker.get("image") == backend.get("image")
    assert worker.get("command") == ["python", "-m", "app.workers"]
    assert worker.get("restart") == "unless-stopped"
    assert worker.get("depends_on", {}).get("backend", {}).get("condition") == (
        "service_healthy"
    )
    uploads = "/app/storage/uploads"
    assert _mount_source(worker, uploads) == _mount_source(backend, uploads)

    runtime = services["response-runtime"]
    if not isinstance(runtime, dict):
        raise AssertionError("response-runtime service must be an object")
    assert runtime.get("image") == backend.get("image")
    assert runtime.get("command") == ["python", "-m", "app.workers.response_runtime"]
    assert runtime.get("restart") == "unless-stopped"
    assert _mount_source(runtime, uploads) == _mount_source(backend, uploads)

    api_env = _environment(backend)
    worker_env = _environment(worker)
    api_ceiling = int(api_env["POOL_SIZE"]) + int(api_env["POOL_MAX_OVERFLOW"])
    worker_ceiling = int(worker_env["POOL_SIZE"]) + int(
        worker_env["POOL_MAX_OVERFLOW"]
    )
    projected = api_ceiling + worker_ceiling + RESPONSE_RUNTIME_CONNECTIONS
    available = SERVER_CONNECTIONS - RESERVED_CONNECTIONS
    assert projected <= available, (
        f"API + worker project {projected} connections but only {available} are "
        "available after the operator reserve"
    )
    print(
        "Production compose worker verified: "
        f"API={api_ceiling}, worker={worker_ceiling}, "
        f"response-runtime={RESPONSE_RUNTIME_CONNECTIONS}, projected={projected}, "
        f"server headroom={SERVER_CONNECTIONS - projected}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
