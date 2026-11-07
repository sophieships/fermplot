"""Release contained attempts recorded under a PID namespace the host proves is gone.

Run it on the host as root, never in a container: only the host's PID namespace shows
every process, and only root can read every process's namespace link. A namespace no
process lives in has lost its init, so no process can enter it again. The command then
finalises each of its unreleased attempts on this boot as ``supervisor_lost`` through
the same finalisers the watchdog uses, after confirming the registered backend absent.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterializationAttempt,
    ResponseJobAttempt,
    ScientificPreviewAttempt,
)
from app.services.attempt_state import AttemptModel, ContainedAttempt, awaiting_release
from app.workers.artifact_control import finalize_attempt as finalize_artifact_attempt
from app.workers.attempt_updates import bound_control_session
from app.workers.preview_control import finalize_preview
from app.workers.process_identity import host_boot_id, pid_namespace_inode
from app.workers.response_control import (
    control_engine,
    finalize_attempt,
    stop_registered_backend,
)

INITIAL_PID_NAMESPACE_INODE = 0xEFFFFFFC
RELEASE_ACTOR = "pid-namespace-release"
SUPERVISOR_LOST = "supervisor_lost"
_NAMESPACE_LINK = re.compile(r"pid:\[(\d+)\]")


class NamespaceInUse(Exception):
    """The host still holds a reference to the PID namespace, or cannot rule one out."""

    def __init__(self, inode: int, references: list[str]) -> None:
        super().__init__(
            f"PID namespace {inode} is not proven gone: " + "; ".join(references)
        )
        self.inode = inode
        self.references = references


class ProcReader(Protocol):
    """The parts of procfs the proof reads."""

    def pids(self) -> list[int]:
        """List the process IDs procfs shows."""

    def pid_namespace(self, pid: int) -> str:
        """Read the target of ``/proc/<pid>/ns/pid``."""

    def mountinfo(self, pid: int) -> str:
        """Read ``/proc/<pid>/mountinfo``."""


@dataclass(frozen=True)
class ProcFs:
    """A procfs mount, the host's by default."""

    root: Path = Path("/proc")

    def pids(self) -> list[int]:
        """List the numeric entries of the procfs root."""
        return sorted(int(entry.name) for entry in self.root.iterdir() if entry.name.isdigit())

    def pid_namespace(self, pid: int) -> str:
        """Read the target of the process's PID namespace link."""
        return os.readlink(self.root / str(pid) / "ns" / "pid")

    def mountinfo(self, pid: int) -> str:
        """Read the process's mount table."""
        return (self.root / str(pid) / "mountinfo").read_text()


def namespace_link_inode(link: str) -> int | None:
    """Return the inode a ``pid:[<inode>]`` namespace link names, or None for anything else."""
    match = _NAMESPACE_LINK.fullmatch(link.strip())
    return int(match.group(1)) if match else None


def nsfs_mount_points(mountinfo: str, inode: int) -> list[str]:
    """Return the mount points where a mount table bind-mounts PID namespace ``inode``."""
    points = []
    for line in mountinfo.splitlines():
        fields = line.split()
        if " - " not in line or len(fields) < 5:
            continue
        fstype = line.split(" - ", 1)[1].split()[0]
        if fstype == "nsfs" and namespace_link_inode(fields[3]) == inode:
            points.append(fields[4])
    return points


def namespace_references(proc: ProcReader, inode: int) -> list[str]:
    """Describe every process and bind mount that refers to PID namespace ``inode``.

    A process that cannot be read counts as a reference, because it cannot be ruled out.
    """
    references: list[str] = []
    mounts: dict[str, int] = {}
    for pid in proc.pids():
        try:
            link = proc.pid_namespace(pid)
            table = proc.mountinfo(pid)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as exc:
            references.append(f"process {pid} cannot be read ({exc.strerror})")
            continue
        if namespace_link_inode(link) == inode:
            references.append(f"process {pid} lives in it")
        for point in nsfs_mount_points(table, inode):
            mounts.setdefault(point, pid)
    references.extend(
        f"it is bind-mounted at {point} (seen by process {pid})" for point, pid in mounts.items()
    )
    return references


def _backend_absent(engine: Engine, model: AttemptModel, attempt: ContainedAttempt) -> bool:
    with Session(engine) as db:
        bound_control_session(db)
        current = db.execute(
            select(model).where(model.id == attempt.id, model.token == attempt.token)
        ).scalar_one_or_none()
        confirmed = current is None or stop_registered_backend(db, current, terminate=True)
        db.commit()
    return confirmed


def _finalize_response(db: Session, attempt: ResponseJobAttempt, backend: bool) -> str | None:
    return finalize_attempt(
        db, job_id=attempt.job_id, attempt_id=attempt.id, token=attempt.token,
        code=SUPERVISOR_LOST, exit_confirmed=True, backend_confirmed=backend,
        actor_name=RELEASE_ACTOR,
    )


def _finalize_preview(db: Session, attempt: ScientificPreviewAttempt, backend: bool) -> str | None:
    return finalize_preview(
        db, preview_id=attempt.id, token=attempt.token, code=SUPERVISOR_LOST, payload=None,
        exit_confirmed=True, backend_confirmed=backend,
    )


def _finalize_artifact(
    db: Session, attempt: ArtifactMaterializationAttempt, backend: bool
) -> str | None:
    return finalize_artifact_attempt(
        db, request_id=attempt.request_id, attempt_id=attempt.id, token=attempt.token,
        code=SUPERVISOR_LOST, exit_confirmed=True, backend_confirmed=backend,
    )


FAMILIES: tuple[tuple[str, AttemptModel, Callable[..., str | None]], ...] = (
    ("response", ResponseJobAttempt, _finalize_response),
    ("preview", ScientificPreviewAttempt, _finalize_preview),
    ("artifact", ArtifactMaterializationAttempt, _finalize_artifact),
)


def release_pid_namespace(
    engine: Engine, *, inode: int, boot_id: UUID, proc: ProcReader
) -> dict[str, object]:
    """Prove PID namespace ``inode`` gone, then release its unreleased attempts on ``boot_id``.

    Raises:
        NamespaceInUse: A process or bind mount still refers to the namespace.
    """
    references = namespace_references(proc, inode)
    if references:
        raise NamespaceInUse(inode, references)
    released: list[dict[str, str]] = []
    retained: list[dict[str, str]] = []
    for family, model, finalize in FAMILIES:
        with Session(engine) as db:
            attempts = db.execute(
                select(model)
                .where(
                    awaiting_release(model),
                    model.host_boot_id == boot_id,
                    model.pid_namespace_inode == inode,
                )
                .order_by(model.claimed_at, model.id)
            ).scalars().all()
            db.expunge_all()
        for attempt in attempts:
            backend = _backend_absent(engine, model, attempt)
            with Session(engine) as db:
                outcome = finalize(db, attempt, backend)
                db.commit()
            if outcome is None:
                continue
            entry = {"family": family, "attempt_id": str(attempt.id)}
            (released if backend else retained).append(entry)
    return {
        "pid_namespace_inode": inode,
        "host_boot_id": str(boot_id),
        "released": released,
        "retained_backend_unconfirmed": retained,
    }


def main() -> int:
    """Release one dead PID namespace's attempts and print each attempt it released or retained."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid-namespace-inode", type=int, required=True)
    args = parser.parse_args()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL is required")
    if os.geteuid() != 0:
        parser.error("run as root: only root can read every process's PID namespace")
    own = pid_namespace_inode()
    if own != INITIAL_PID_NAMESPACE_INODE:
        parser.error(f"run on the host: this process is in PID namespace {own}")
    engine = control_engine(database_url, RELEASE_ACTOR)
    try:
        result = release_pid_namespace(
            engine, inode=args.pid_namespace_inode, boot_id=host_boot_id(), proc=ProcFs()
        )
    except NamespaceInUse as refusal:
        print(refusal, file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    for state in ("released", "retained_backend_unconfirmed"):
        for attempt in result[state]:
            print(f"{state} {attempt['family']} attempt {attempt['attempt_id']}")
    if not result["released"] and not result["retained_backend_unconfirmed"]:
        print(f"PID namespace {args.pid_namespace_inode} has no unreleased attempts on this boot")
    return 1 if result["retained_backend_unconfirmed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
