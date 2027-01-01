"""Settle scalar reservations whose job claim ended without publishing or releasing them."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy import Engine, select, tuple_
from sqlalchemy.orm import Session

from app.core.clock import transaction_now
from app.core.response_job_status import RETAINED_JOB_KINDS
from app.models.domain import Job, ScientificBlob, ScientificStorageReservation
from app.services.retained_storage import (
    ReservationReconciliation,
    RetainedStorageError,
    assert_retained_paths_unpinned,
    release_scientific_reserve,
    remove_row_less_leftovers,
)

SCALAR_RECONCILE_BATCH = 1000
MAX_LEFTOVERS = 1024
_PREFIX = re.compile(r"[0-9a-f]{2}")
_DIGEST = re.compile(r"[0-9a-f]{64}")

type RowLess = tuple[Path, ...] | None


def _row_less_chunks(db: Session, storage_root: Path, workspace_id: UUID) -> RowLess:
    """Return each file in the workspace's chunk tree that no blob row names.

    A chunk install creates only ``<aa>/<digest>`` files and ``<aa>/.pending-*``
    temporaries there. None means something in the tree is not plainly an install's.
    """
    root = storage_root.absolute()
    tree = root / ".scientific-inputs" / str(workspace_id)
    if tree.is_symlink() or (tree.exists() and not tree.is_dir()):
        return None
    if not tree.exists():
        return ()
    named = set(
        db.scalars(
            select(ScientificBlob.storage_key).where(ScientificBlob.workspace_id == workspace_id)
        )
    )
    found = []
    for prefix in tree.iterdir():
        if prefix.is_symlink() or not prefix.is_dir() or not _PREFIX.fullmatch(prefix.name):
            return None
        for entry in prefix.iterdir():
            if entry.is_symlink() or not entry.is_file():
                return None
            pending = entry.name.startswith(".pending-")
            if not pending and not (
                _DIGEST.fullmatch(entry.name) and entry.name.startswith(prefix.name)
            ):
                return None
            if pending or str(entry.relative_to(root)) not in named:
                found.append(entry)
    return tuple(found)


def _plan_scalar_reconciliation(
    job: Job | None,
    reservation: ScientificStorageReservation,
    row_less: RowLess,
    cutoff: datetime,
) -> tuple[Literal["abandoned", "needs_operator"], str | None]:
    """Decide from the job's durable state whether its reservation can be released.

    A scalar reservation names its job and the lease token of the claim that made it.
    Publication settles the reservation in its own transaction, so an active one means
    that claim did not publish with it. A claim's release, or a later claim, is no
    earlier than the end of its body, and the job's ``finished_at``, current
    ``claimed_at`` or ``run_after`` is no earlier than that release. Chunk installs
    write and commit under the shared volume lock, so under the exclusive lock every
    row-less file in the workspace's tree is an interrupted install's, and the
    reservation is released only after all of them are removed.
    """
    if (
        job is None
        or job.workspace_id != reservation.workspace_id
        or job.kind not in RETAINED_JOB_KINDS
    ):
        return "needs_operator", "attempt_missing"
    if job.lease_token == reservation.attempt_id:
        return "needs_operator", "attempt_unreleased"
    if job.backend_pid is not None:
        return "needs_operator", "backend_unconfirmed"
    released_by = job.finished_at or job.claimed_at or job.run_after
    if released_by >= cutoff:
        return "needs_operator", "attempt_recently_released"
    if row_less is None or len(row_less) > MAX_LEFTOVERS:
        return "needs_operator", "writer_files_present"
    return "abandoned", None


def _stale_reservations(
    bind: Engine, cutoff: datetime
) -> Iterator[tuple[ScientificStorageReservation, Job | None]]:
    reservation = ScientificStorageReservation
    query = (
        select(reservation, Job)
        .outerjoin(Job, Job.id == reservation.request_id)
        .where(
            reservation.purpose == "scalar",
            reservation.state == "active",
            reservation.created_at < cutoff,
        )
        .order_by(reservation.created_at, reservation.id)
        .limit(SCALAR_RECONCILE_BATCH)
    )
    page = query
    while True:
        with Session(bind) as db:
            rows = db.execute(page).all()
        for item, job in rows:
            yield item, job
        if len(rows) < SCALAR_RECONCILE_BATCH:
            return
        last = rows[-1][0]
        page = query.where(
            tuple_(reservation.created_at, reservation.id) > (last.created_at, last.id)
        )


def reconcile_scalar_reservations(
    bind: Engine, *, storage_root: Path, older_than: timedelta, apply: bool
) -> list[ReservationReconciliation]:
    """Abandon active scalar reservations whose claim was released without publishing.

    Only reservations, and claim releases, older than ``older_than`` are considered.
    An abandon first removes every row-less chunk file in the workspace's tree that an
    earlier abandon in this pass has not removed, after re-checking under whole-volume
    exclusion that no blob or manifest source names them; blobs the claim committed
    keep their accounted bytes. A dry run reports the same outcomes and paths without
    changing anything.
    """
    with Session(bind) as db:
        cutoff = transaction_now(db) - older_than
    trees: dict[UUID, RowLess] = {}
    results = []
    for reservation, job in _stale_reservations(bind, cutoff):
        workspace_id = reservation.workspace_id
        if workspace_id not in trees:
            with Session(bind) as db:
                trees[workspace_id] = _row_less_chunks(db, storage_root, workspace_id)
        tree = trees[workspace_id]
        outcome, reason = _plan_scalar_reconciliation(job, reservation, tree, cutoff)
        leftovers = tree or () if outcome == "abandoned" else ()
        if apply and outcome == "abandoned":
            try:
                if leftovers:
                    remove_row_less_leftovers(
                        bind,
                        leftovers,
                        storage_root,
                        lambda db, leftovers=leftovers: assert_retained_paths_unpinned(
                            db, storage_root=storage_root, paths=leftovers
                        ),
                    )
                trees[workspace_id] = ()
                release_scientific_reserve(
                    bind, workspace_id, reservation.id, storage_root=storage_root
                )
            except RetainedStorageError as exc:
                outcome, reason = "needs_operator", exc.code
        elif outcome == "abandoned":
            trees[workspace_id] = ()
        results.append(
            ReservationReconciliation.of(
                "scalar", reservation, outcome, reason, leftovers, storage_root
            )
        )
    return results
