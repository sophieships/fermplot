"""The `export-worker` compose service: prove the sandbox, register, heartbeat, render.

The worker refuses to register, and therefore no export command is accepted, unless the
bundled renderer proves on this host that Chromium starts sandboxed and that a render
child has no network. It runs only in the dedicated export image on Linux.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.workers.export_control import (
    heartbeat_worker,
    register_worker,
    retire_worker,
)
from app.workers.export_supervisor import DATA_LIMIT_BYTES, ExportSupervisor
from app.workers.process_identity import HostIdentity, require_linux_pidfd
from app.workers.response_control import control_engine
from app.workers.response_runtime import install_stop_signals
from app.workers.thread_death import exit_on_thread_death

logger = logging.getLogger(__name__)
DEFAULT_RENDER_ROOT = "/opt/fermplot-export"
DEFAULT_TEMP_DIR = "/tmp/fermplot-export"
NODE_HEAP_MB = 768


def renderer_build(build_manifest: bytes) -> str:
    """Hash the image's build manifest into the build identity every row carries."""
    return sha256_hex(build_manifest)


def build_digests(manifest: dict) -> dict[str, str]:
    """Select the per-component digests the stored file records beside the image build."""
    return {
        "renderer": str(manifest["renderer_sha256"]),
        "profile_sha256": str(manifest["profile_sha256"]),
        "echarts_sha256": str(manifest["echarts_sha256"]),
        "fonts": str(manifest["fonts_sha256"]),
        "browser_package": str(manifest["browser_package"]),
        "browser_sha256": str(manifest["browser_sha256"]),
        "node_sha256": str(manifest["node_sha256"]),
    }


def build_supervisor() -> tuple[ExportSupervisor, dict, float, object]:
    """Construct the supervisor from the environment and the image build manifest."""
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    require_linux_pidfd()
    render_root = Path(os.getenv("EXPORT_RENDER_ROOT", DEFAULT_RENDER_ROOT))
    build_bytes = (render_root / "build.json").read_bytes()
    build = json.loads(build_bytes)
    temp_root = Path(os.getenv("EXPORT_TEMP_DIR", DEFAULT_TEMP_DIR))
    temp_root.mkdir(parents=True, exist_ok=True)
    instance = UUID(os.environ["EXPORT_SERVICE_INSTANCE_ID"]) if os.getenv(
        "EXPORT_SERVICE_INSTANCE_ID"
    ) else uuid4()
    engine = control_engine(os.environ["DATABASE_URL"], "fermplot-export-worker")
    supervisor = ExportSupervisor(
        engine,
        host=HostIdentity.local(instance),
        service_instance_id=instance,
        renderer_build=renderer_build(build_bytes),
        render_command=[
            "node",
            f"--max-old-space-size={NODE_HEAP_MB}",
            str(render_root / "render.js"),
        ],
        temp_root=temp_root,
        data_limit_bytes=DATA_LIMIT_BYTES,
        build_digests=build_digests(build),
    )
    poll_seconds = 2.0
    return supervisor, build, poll_seconds, engine


def main() -> int:
    """Prove the sandbox, register the worker and render until SIGTERM or SIGINT."""
    supervisor, build, poll_seconds, engine = build_supervisor()
    probe = supervisor.probe()
    if not probe["ok"]:
        logger.error("Export worker refuses to register; probe failed: %s", probe)
        engine.dispose()
        return 1
    sandbox = f"namespace+seccomp-bpf:{probe['sandbox']['seccompRenderers']}"
    logger.info(
        "Export worker probe passed: sandbox=%s network=%s browser=%s",
        sandbox,
        probe["network"],
        probe["browser"],
    )
    instance = supervisor.service_instance_id
    stopping = threading.Event()
    install_stop_signals(stopping)
    with Session(engine) as db:
        register_worker(
            db,
            service_instance_id=instance,
            host=supervisor.host,
            pid=os.getpid(),
            renderer_profile=build["profile"],
            renderer_build=supervisor.renderer_build,
            sandbox=sandbox,
        )

    def heartbeat() -> None:
        while not stopping.wait(supervisor.heartbeat_seconds):
            try:
                with Session(engine) as db:
                    registered = heartbeat_worker(db, instance)
            except SQLAlchemyError as exc:
                logger.warning("Export worker heartbeat failed (%s); retrying", exc)
                continue
            if not registered:
                logger.error("Worker registration disappeared; stopping")
                stopping.set()

    exit_on_thread_death()
    beating = threading.Thread(target=heartbeat, name="export-heartbeat", daemon=True)
    beating.start()
    try:
        supervisor.run_until_stopped(stopping, poll_seconds=poll_seconds)
    finally:
        stopping.set()
        beating.join(timeout=supervisor.heartbeat_seconds * 2)
        with Session(engine) as db:
            retire_worker(db, instance)
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
