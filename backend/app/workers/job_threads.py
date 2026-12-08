"""Run every registered job kind on worker threads.

Each kind has one loop thread that claims one job at a time and calls its body in this
process under ``run_watched``. The exit is confirmed when the body returns; the backend
is confirmed by the backend stop. A reaper thread recovers jobs that no loop of this
process is running, and a wake thread starts an idle loop when an enqueue commits.
"""

from __future__ import annotations

import os
import threading

from sqlalchemy import Engine

from app.core.attempt_policies import reaper_interval
from app.core.env import env_float
from app.db.database import DATABASE_URL
from app.services.system_recompute import WAKE_KIND

# Importing a kind's module registers it.
from app.workers import artifact_control as artifact_control
from app.workers import ingestion as ingestion
from app.workers import preview_control as preview_control
from app.workers import response_control as response_control
from app.workers import source_profile_tables as source_profile_tables
from app.workers import system_recompute
from app.workers.attempt_updates import control_engine
from app.workers.job_kinds import JobKind, registered_kinds
from app.workers.job_loop import JobReaper, KindLoop
from app.workers.job_wake import JobWake
from app.workers.job_watch import ExitProcess


def _poll_seconds(kind: JobKind) -> float:
    if kind.poll_setting is None:
        return kind.poll_seconds
    return env_float(kind.poll_setting, default=kind.poll_seconds, minimum=0, blank="default")


def start_job_threads(
    stopping: threading.Event, *, recompute_engine: Engine, exit_process: ExitProcess = os._exit
) -> tuple[list[threading.Thread], list[Engine]]:
    """Start a loop per job kind, the reaper, the recompute check and the wake listener.

    Returns the started threads and the engines to dispose once they have joined.

    Raises:
        RuntimeError: A kind refuses a setting of the environment.
    """
    kinds = {
        f"{kind.name.replace('_', '-')}-jobs": kind.configure(kind) if kind.configure else kind
        for kind in registered_kinds()
    }
    engines = {
        name: control_engine(DATABASE_URL, f"fermplot-{name}") for name in (*kinds, "job-reaper")
    }
    loops = {
        name: KindLoop(engines[name], kind, exit_process=exit_process)
        for name, kind in kinds.items()
    }
    reaper = JobReaper(engines["job-reaper"], list(loops.values()))
    wake = JobWake(DATABASE_URL, [*(kind.name for kind in kinds.values()), WAKE_KIND])
    threads = [
        threading.Thread(
            target=loop.run_until_stopped,
            args=(stopping,),
            kwargs={
                "poll_seconds": _poll_seconds(kinds[name]),
                "wake": wake.event(kinds[name].name),
            },
            name=name,
        )
        for name, loop in loops.items()
    ]
    threads.append(
        threading.Thread(
            target=reaper.run_until_stopped,
            args=(stopping, reaper_interval()),
            name="job-reaper",
        )
    )
    threads.append(
        threading.Thread(
            target=system_recompute.run_until_stopped,
            args=(recompute_engine, stopping),
            kwargs={"wake": wake.event(WAKE_KIND)},
            name="system-recompute",
        )
    )
    threads.append(
        threading.Thread(target=wake.run_until_stopped, args=(stopping,), name="job-wake")
    )
    for thread in threads:
        thread.start()
    return threads, list(engines.values())
