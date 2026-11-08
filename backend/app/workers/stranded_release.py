"""Release contained attempts whose PID namespace or boot the host proves is gone.

Run it on the host as root, never in a container: only the host's PID namespace shows
every process, only root can read every process's namespace link, and only the host's
journal lists its earlier boots. A PID namespace no process lives in has lost its init,
so no process can enter it again, and an earlier boot of this host has no process left.
The command then finalises each unreleased attempt as ``supervisor_lost`` through the
finalisers the watchdog uses, after confirming the registered backend absent.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

from sqlalchemy import ColumnElement, Engine, select
from sqlalchemy.orm import Session

from app.core.response_job_status import ResponseFailureCode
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
RELEASE_ACTOR = "stranded-attempt-release"
SUPERVISOR_LOST = "supervisor_lost"
_NAMESPACE_LINK = re.compile(r"pid:\[(\d+)\]")
_BOOT_ID = re.compile(r"[0-9a-f]{32}")

type Released = dict[str, list[dict[str, str]]]


class NotProvenGone(Exception):
    """The host cannot prove that what attempts were recorded under is gone."""

    def __init__(self, subject: str, reasons: list[str]) -> None:
        super().__init__(f"{subject} is not proven gone: " + "; ".join(reasons))
        self.reasons = reasons


class NamespaceInUse(NotProvenGone):
    """The host still holds a reference to the PID namespace, or cannot rule one out."""

    def __init__(self, inode: int, references: list[str]) -> None:
        super().__init__(f"PID namespace {inode}", references)
        self.inode = inode


class BootNotProven(NotProvenGone):
    """The host journal does not show the boot as an earlier boot of this host."""

    def __init__(self, boot_id: UUID, reason: str) -> None:
        super().__init__(f"Boot {boot_id}", [reason])
        self.boot_id = boot_id


class JournalUnreadable(Exception):
    """The journal's boot list could not be read."""


class ProcReader(Protocol):
    """The parts of procfs the namespace proof reads."""

    def pids(self) -> list[int]:
        """List the process IDs procfs shows."""

    def pid_namespace(self, pid: int) -> str:
        """Read the target of ``/proc/<pid>/ns/pid``."""

    def mountinfo(self, pid: int) -> str:
        """Read ``/proc/<pid>/mountinfo``."""


class BootJournal(Protocol):
    """The host journal's list of boots."""

    def list_boots(self) -> str:
        """Return ``journalctl --list-boots`` output, JSON or plain text.

        Raises:
            JournalUnreadable: The journal could not be read.
        """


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


@dataclass(frozen=True)
class Journalctl:
    """The host's systemd journal."""

    def _list(self, *options: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["journalctl", "--list-boots", "--no-pager", *options],
                capture_output=True, text=True, check=False, timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise JournalUnreadable(str(exc)) from exc

    def list_boots(self) -> str:
        """List boots as JSON, or as plain text where this systemd cannot."""
        listed = self._list("--output=json")
        if listed.returncode != 0:
            listed = self._list()
        if listed.returncode != 0:
            raise JournalUnreadable(listed.stderr.strip() or f"journalctl exit {listed.returncode}")
        return listed.stdout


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
    An unreaped process has dropped its mount namespace, so its mount table reads EINVAL
    and holds no bind mount, but its PID namespace link still resolves and is checked.
    """
    references: list[str] = []
    mounts: dict[str, int] = {}
    for pid in proc.pids():
        try:
            link = proc.pid_namespace(pid)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as exc:
            references.append(f"process {pid} cannot be read ({exc.strerror})")
            continue
        if namespace_link_inode(link) == inode:
            references.append(f"process {pid} lives in it")
        try:
            table = proc.mountinfo(pid)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as exc:
            if exc.errno != errno.EINVAL:
                references.append(f"process {pid} mount table cannot be read ({exc.strerror})")
            continue
        for point in nsfs_mount_points(table, inode):
            mounts.setdefault(point, pid)
    references.extend(
        f"it is bind-mounted at {point} (seen by process {pid})" for point, pid in mounts.items()
    )
    return references


def listed_boots(output: str) -> list[UUID]:
    """Return the boot ids a ``journalctl --list-boots`` listing names, JSON or plain text.

    Raises:
        ValueError: JSON output that is not a list of boots with ids.
    """
    text = output.strip()
    if text.startswith("["):
        try:
            return [UUID(entry["boot_id"]) for entry in json.loads(text)]
        except (KeyError, TypeError) as exc:
            raise ValueError(f"unexpected JSON boot list: {exc!r}") from exc
    boots = []
    for line in text.splitlines():
        token = next((token for token in line.split() if _BOOT_ID.fullmatch(token)), None)
        if token is not None:
            boots.append(UUID(token))
    return boots


def previous_boot_refusal(journal: BootJournal, boot_id: UUID, current: UUID) -> str | None:
    """Say why ``boot_id`` is not proven an earlier boot of this host, or None when it is.

    An id the journal does not list may be another host's, so absence is never proof.
    """
    if boot_id == current:
        return "it is the current boot"
    try:
        boots = listed_boots(journal.list_boots())
    except (JournalUnreadable, ValueError) as exc:
        return f"the journal's boot list cannot be read ({exc})"
    if not any(boot != current for boot in boots):
        return "the journal keeps no earlier boots (is its storage volatile?)"
    if boot_id not in boots:
        return "the journal does not list it as a boot of this host"
    return None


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
        code=ResponseFailureCode.SUPERVISOR_LOST, exit_confirmed=True,
        backend_confirmed=backend, actor_name=RELEASE_ACTOR,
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
        actor_name=RELEASE_ACTOR,
    )


FAMILIES: tuple[tuple[str, AttemptModel, Callable[..., str | None]], ...] = (
    ("response", ResponseJobAttempt, _finalize_response),
    ("preview", ScientificPreviewAttempt, _finalize_preview),
    ("artifact", ArtifactMaterializationAttempt, _finalize_artifact),
)


def _release(
    engine: Engine, recorded_under: Callable[[AttemptModel], ColumnElement[bool]]
) -> Released:
    released: list[dict[str, str]] = []
    retained: list[dict[str, str]] = []
    for family, model, finalize in FAMILIES:
        with Session(engine) as db:
            attempts = db.execute(
                select(model)
                .where(awaiting_release(model), recorded_under(model))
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
    return {"released": released, "retained_backend_unconfirmed": retained}


def release_pid_namespace(
    engine: Engine, *, inode: int, boot_id: UUID, proc: ProcReader
) -> Released:
    """Prove PID namespace ``inode`` gone, then release its unreleased attempts on ``boot_id``.

    Raises:
        NamespaceInUse: A process or bind mount still refers to the namespace.
    """
    references = namespace_references(proc, inode)
    if references:
        raise NamespaceInUse(inode, references)
    return _release(
        engine,
        lambda model: (model.host_boot_id == boot_id) & (model.pid_namespace_inode == inode),
    )


def release_previous_boot(
    engine: Engine, *, boot_id: UUID, current_boot_id: UUID, journal: BootJournal
) -> Released:
    """Prove ``boot_id`` an earlier boot of this host, then release its unreleased attempts.

    Raises:
        BootNotProven: It is the current boot, or the journal does not list it.
    """
    refusal = previous_boot_refusal(journal, boot_id, current_boot_id)
    if refusal is not None:
        raise BootNotProven(boot_id, refusal)
    return _release(engine, lambda model: model.host_boot_id == boot_id)


def main() -> int:
    """Release a dead PID namespace's or an earlier boot's attempts and print each one."""
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pid-namespace-inode", type=int)
    target.add_argument("--host-boot-id", type=UUID)
    args = parser.parse_args()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL is required")
    if os.geteuid() != 0:
        parser.error("run as root: only root can read every process and the whole journal")
    own = pid_namespace_inode()
    if own != INITIAL_PID_NAMESPACE_INODE:
        parser.error(f"run on the host: this process is in PID namespace {own}")
    engine = control_engine(database_url, RELEASE_ACTOR)
    try:
        if args.host_boot_id is None:
            subject = f"PID namespace {args.pid_namespace_inode}"
            result = release_pid_namespace(
                engine, inode=args.pid_namespace_inode, boot_id=host_boot_id(), proc=ProcFs()
            )
        else:
            subject = f"Boot {args.host_boot_id}"
            result = release_previous_boot(
                engine, boot_id=args.host_boot_id, current_boot_id=host_boot_id(),
                journal=Journalctl(),
            )
    except NotProvenGone as refusal:
        print(refusal, file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    for state, attempts in result.items():
        for attempt in attempts:
            print(f"{state} {attempt['family']} attempt {attempt['attempt_id']}")
    if not any(result.values()):
        print(f"{subject} has no unreleased attempts")
    return 1 if result["retained_backend_unconfirmed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
