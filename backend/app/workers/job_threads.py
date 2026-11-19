"""Run every registered job kind and response previews on worker threads.

Each kind, and previews, has one loop thread that claims one job at a time and calls its
body in this process under ``run_watched``. The exit is confirmed when the body returns;
the backend is confirmed by the backend stop. A reaper thread recovers previews and jobs
that no loop of this process is running.
"""

from __future__ import annotations

import logging
import os
import threading
from functools import partial

from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import watchdog_interval
from app.core.env import env_float
from app.db.database import DATABASE_URL
from app.schemas.response_preview import PreviewChildSuccess, PreviewClaim
from app.services.upload_storage import resolve_upload_storage_dir
# Importing a kind's module registers it.
from app.workers import artifact_control as artifact_control
from app.workers import preview_child
from app.workers import response_control as response_control
from app.workers.attempt_updates import bound_control_session, control_engine
from app.workers.job_kinds import JobKind, registered_kinds
from app.workers.job_loop import JobLoop, JobReaper, KindLoop
from app.workers.job_watch import ExitProcess, run_watched
from app.workers.preview_control import (
    claim_next_preview,
    finalize_preview,
    preview_refused,
    stop_preview_backend,
)
from app.workers.preview_watchdog import PreviewWatchdog
from app.workers.preview_watchdog import run_until_stopped as reap_until_stopped
from app.workers.process_identity import local_identity

logger = logging.getLogger(__name__)
REFUSAL_POLL_SECONDS = 0.2

class PreviewLoop(JobLoop):
    """Run response previews one at a time as calls in this process.

    ``body`` receives the claim and keyword arguments ``stop`` and ``deadline_monotonic``.
    A stopping worker lets a preview finish inside its ten seconds.
    """

    def run_once(self) -> bool:
        """Claim and run one preview; return whether any was claimed."""
        with Session(self._engine) as db:
            claim = claim_next_preview(
                db,
                host=self._host,
                supervisor_pid=os.getpid(),
                supervisor_start_ticks=self._start_ticks,
            )
        if claim is None:
            return False
        self.run_preview(claim)
        return True

    def run_preview(self, claim: PreviewClaim) -> None:
        """Evaluate ``claim`` under a watch and finalise it with its exit confirmed."""
        self.current = claim.preview_id
        report = refusal = None
        try:
            deadline = self._deadline_monotonic(claim.deadline_at)
            outcome, refusal = run_watched(
                lambda stop: self._body(claim, stop=stop, deadline_monotonic=deadline),
                deadline=deadline,
                heartbeat=partial(self._refused, claim),
                heartbeat_seconds=REFUSAL_POLL_SECONDS,
                stopping=self._stopping,
                stopped_code=None,
                stop_backend=partial(self._stop_backend, claim),
                exit_process=self._exit,
            )
            if isinstance(outcome, PreviewChildSuccess):
                report = outcome
            elif refusal is None:
                refusal = outcome.code
        finally:
            try:
                backend_confirmed = self._stop_backend(claim, terminate=True)
                self._finalise(claim, report, refusal, True, backend_confirmed)
            finally:
                self.current = None

    def _refused(self, claim: PreviewClaim) -> str | None:
        with Session(self._engine) as db:
            bound_control_session(db)
            return preview_refused(db, claim)

    def _stop_backend(self, claim: PreviewClaim, *, terminate: bool) -> bool:
        try:
            with Session(self._engine) as db:
                bound_control_session(db)
                confirmed = stop_preview_backend(
                    db, claim.preview_id, claim.token, terminate=terminate
                )
                db.commit()
            return confirmed
        except DBAPIError:
            logger.exception(
                "Backend stop unconfirmed for preview %s; occupancy retained", claim.preview_id
            )
            return False

    def _finalise(
        self,
        claim: PreviewClaim,
        report: PreviewChildSuccess | None,
        refusal: str | None,
        exited: bool,
        backend_confirmed: bool,
    ) -> None:
        code = refusal if refusal is not None else "preview_internal_error"
        payload = None
        if report is not None:
            code, payload = "prepared", report.preview
        with Session(self._engine) as db:
            reason = finalize_preview(
                db,
                preview_id=claim.preview_id,
                token=claim.token,
                code=code,
                payload=payload,
                exit_confirmed=exited,
                backend_confirmed=backend_confirmed,
            )
            db.commit()
        if reason is None:
            logger.warning("Preview %s was already finalised by another owner", claim.preview_id)
        elif not exited or not backend_confirmed:
            logger.warning("Preview %s stays held pending containment proof", claim.preview_id)


def _poll_seconds(kind: JobKind) -> float:
    if kind.poll_setting is None:
        return kind.poll_seconds
    return env_float(kind.poll_setting, default=kind.poll_seconds, minimum=0, blank="default")


def start_job_threads(
    stopping: threading.Event, *, exit_process: ExitProcess = os._exit
) -> tuple[list[threading.Thread], list[Engine]]:
    """Start a loop per job kind, the preview loop and the reaper.

    Returns the started threads and the engines to dispose once they have joined.

    Raises:
        RuntimeError: A kind refuses a setting of the environment.
    """
    host, start_ticks = local_identity()
    kinds = {
        f"{kind.name.replace('_', '-')}-jobs": kind.configure(kind) if kind.configure else kind
        for kind in registered_kinds()
    }
    engines = {
        name: control_engine(DATABASE_URL, f"fermplot-{name}")
        for name in (*kinds, "preview-jobs", "job-reaper")
    }
    identity = {"host": host, "start_ticks": start_ticks, "exit_process": exit_process}
    kind_loops = {name: KindLoop(engines[name], kind, **identity) for name, kind in kinds.items()}
    preview_loop = PreviewLoop(
        engines["preview-jobs"],
        body=partial(
            preview_child.run_preview,
            database_url=DATABASE_URL,
            storage_root=resolve_upload_storage_dir(),
        ),
        **identity,
    )
    loops: dict[str, tuple[JobLoop, float]] = {
        **{name: (loop, _poll_seconds(kinds[name])) for name, loop in kind_loops.items()},
        "preview-jobs": (
            preview_loop,
            env_float("RESPONSE_PREVIEW_POLL_SECONDS", default=0.2, minimum=0, blank="default"),
        ),
    }
    reaper = JobReaper(
        PreviewWatchdog(
            engines["job-reaper"],
            running=lambda preview_id: preview_loop.current == preview_id,
        ),
        engines["job-reaper"],
        list(kind_loops.values()),
    )
    threads = [
        threading.Thread(
            target=loop.run_until_stopped,
            args=(stopping,),
            kwargs={"poll_seconds": poll_seconds},
            name=name,
        )
        for name, (loop, poll_seconds) in loops.items()
    ]
    threads.append(
        threading.Thread(
            target=reap_until_stopped,
            args=(reaper, stopping, watchdog_interval()),
            name="job-reaper",
        )
    )
    for thread in threads:
        thread.start()
    return threads, list(engines.values())
