"""Run every registered job kind on worker threads.

Each loop thread claims one job at a time and calls its body in this
process under ``run_watched``. The exit is confirmed when the body returns; the backend
is confirmed by the backend stop. A reaper thread recovers jobs that no loop of this
process is running, and a wake thread starts an idle loop when an enqueue commits.
"""

from __future__ import annotations

import os
import threading
from dataclasses import replace

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.attempt_policies import reaper_interval
from app.core.env import env_float
from app.db.database import DATABASE_URL
from app.models import domain as models
from app.services.system_recompute import WAKE_KIND

# Importing a kind's module registers it.
from app.workers import artifact_control as artifact_control
from app.workers import ingestion as ingestion
from app.workers import preview_control as preview_control
from app.workers import response_control as response_control
from app.workers import source_preview as source_preview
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


def _small_file(db: Session, job: models.Job) -> bool:
    if job.kind == source_preview.SOURCE_PREVIEW_KIND.name:
        size = db.scalar(
            select(models.StagedSourceFile.size_bytes)
            .join(
                models.SourcePreviewJob,
                models.SourcePreviewJob.source_file_id == models.StagedSourceFile.id,
            )
            .where(models.SourcePreviewJob.id == job.id)
        )
    else:
        size = db.scalar(
            select(models.UploadedFile.file_size)
            .join(models.DataSource, models.DataSource.uploaded_file_id == models.UploadedFile.id)
            .join(models.IngestionJob, models.IngestionJob.data_source_id == models.DataSource.id)
            .where(models.IngestionJob.id == job.id)
        )
    return size is not None and size <= 512 * 1024


def start_job_threads(
    stopping: threading.Event, *, recompute_engine: Engine, exit_process: ExitProcess = os._exit
) -> tuple[list[threading.Thread], list[Engine]]:
    """Start a loop per job kind, the reaper, the recompute check and the wake listener.

    Returns the started threads and the engines to dispose once they have joined. If a
    thread cannot start, sets ``stopping`` and ends the threads and engines before raising.

    Raises:
        RuntimeError: A kind refuses a setting of the environment.
    """
    kinds = {
        f"{kind.name.replace('_', '-')}-jobs": kind.configure(kind) if kind.configure else kind
        for kind in registered_kinds()
    }
    # Serialize memory-heavy reads before claiming, outside the lease and its deadlines.
    heavy = threading.Lock()
    small = threading.Lock()
    slots = {"source-profile-tables-jobs": heavy}
    for name in ("source-preview-jobs", "ingestion-jobs"):
        kinds[f"small-{name}"] = replace(kinds[name], admit=_small_file)
        slots[name] = heavy
        slots[f"small-{name}"] = small
    poll_seconds = {name: _poll_seconds(kind) for name, kind in kinds.items()}
    reaper_seconds = reaper_interval()
    engines = {
        name: control_engine(DATABASE_URL, f"fermplot-{name}") for name in (*kinds, "job-reaper")
    }
    loops = {
        name: KindLoop(engines[name], kind, exit_process=exit_process)
        for name, kind in kinds.items()
    }
    reaper = JobReaper(engines["job-reaper"], list(loops.values()))
    wake = JobWake(DATABASE_URL, [*(kind.name for kind in kinds.values()), WAKE_KIND])
    # First: idle loops wait on their wake events, and only this thread sets those on stop, so
    # a failed start could otherwise not join them before their poll.
    threads = [threading.Thread(target=wake.run_until_stopped, args=(stopping,), name="job-wake")]
    threads.extend(
        threading.Thread(
            target=loop.run_until_stopped,
            args=(stopping,),
            kwargs={
                "poll_seconds": poll_seconds[name],
                "wake": wake.event(kinds[name].name, int(name.startswith("small-"))),
                "slot": slots.get(name),
            },
            name=name,
        )
        for name, loop in loops.items()
    )
    threads.append(
        threading.Thread(
            target=reaper.run_until_stopped,
            args=(stopping, reaper_seconds),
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
    started: list[threading.Thread] = []
    try:
        for thread in threads:
            thread.start()
            started.append(thread)
    except Exception:
        stopping.set()
        for thread in started:
            thread.join()
        for engine in engines.values():
            engine.dispose()
        raise
    return threads, list(engines.values())
