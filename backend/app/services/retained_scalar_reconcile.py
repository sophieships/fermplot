"""Settle scalar reservations whose attempt ended without publishing or releasing them."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.models.domain import ResponseJobAttempt, ScientificBlob, ScientificStorageReservation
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

type RowLess = tuple[tuple[Path, datetime], ...] | None


def _row_less_chunks(db: Session, storage_root: Path, workspace_id: UUID) -> RowLess:
    """Return each file in the workspace's chunk tree that no blob row names, with its mtime.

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
                written = datetime.fromtimestamp(entry.stat().st_mtime, timezone.utc)
                found.append((entry, written))
    return tuple(found)


def _plan_scalar_reconciliation(
    db: Session,
    reservation: ScientificStorageReservation,
    row_less: RowLess,
    cutoff: datetime,
) -> tuple[Literal["abandoned", "needs_operator"], str | None, tuple[Path, ...]]:
    """Decide from the attempt's durable state whether its reservation can be released.

    Publication settles the reservation in its own transaction, so an active one means
    the job did not publish with it. Once the attempt is released its child has exited,
    and a row-less chunk file written before that release may be its interrupted install.
    A row-less file written after the release belongs to another attempt and is kept.
    """
    attempt = db.get(ResponseJobAttempt, reservation.attempt_id)
    if attempt is None or attempt.workspace_id != reservation.workspace_id:
        return "needs_operator", "attempt_missing", ()
    if attempt.released_at is None:
        return "needs_operator", "attempt_unreleased", ()
    if attempt.released_at >= cutoff:
        return "needs_operator", "attempt_recently_released", ()
    if row_less is None:
        return "needs_operator", "writer_files_present", ()
    leftovers = tuple(path for path, written in row_less if written < attempt.released_at)
    if len(leftovers) > MAX_LEFTOVERS:
        return "needs_operator", "writer_files_present", ()
    return "abandoned", None, leftovers


def reconcile_scalar_reservations(
    bind: Engine, *, storage_root: Path, older_than: timedelta, apply: bool
) -> list[ReservationReconciliation]:
    """Abandon active scalar reservations whose attempt was released without publishing.

    Only reservations, and attempt releases, older than ``older_than`` are considered.
    An abandon first removes the row-less chunk files the attempt may have left, after
    re-checking under whole-volume exclusion that no blob or manifest source names
    them; blobs the attempt committed keep their accounted bytes. A dry run reports the
    same outcomes and paths without changing anything.
    """
    with Session(bind) as db:
        cutoff = db.scalar(select(func.now())) - older_than
        reservations = db.scalars(
            select(ScientificStorageReservation)
            .where(
                ScientificStorageReservation.purpose == "scalar",
                ScientificStorageReservation.state == "active",
                ScientificStorageReservation.created_at < cutoff,
            )
            .order_by(ScientificStorageReservation.created_at)
            .limit(SCALAR_RECONCILE_BATCH)
        ).all()
        trees: dict[UUID, RowLess] = {}
        planned = []
        for reservation in reservations:
            if reservation.workspace_id not in trees:
                trees[reservation.workspace_id] = _row_less_chunks(
                    db, storage_root, reservation.workspace_id
                )
            row_less = trees[reservation.workspace_id]
            planned.append(
                (reservation, *_plan_scalar_reconciliation(db, reservation, row_less, cutoff))
            )
    results = []
    for reservation, outcome, reason, leftovers in planned:
        if apply and outcome == "abandoned":
            try:
                if leftovers:
                    remove_row_less_leftovers(
                        bind, leftovers, storage_root,
                        lambda db: assert_retained_paths_unpinned(
                            db, storage_root=storage_root, paths=leftovers
                        ),
                    )
                release_scientific_reserve(
                    bind, reservation.workspace_id, reservation.id, storage_root=storage_root
                )
            except RetainedStorageError as exc:
                outcome, reason = "needs_operator", exc.code
        results.append(
            ReservationReconciliation(
                purpose="scalar",
                reservation_id=reservation.id,
                workspace_id=reservation.workspace_id,
                request_id=reservation.request_id,
                byte_ceiling=reservation.byte_ceiling,
                created_at=reservation.created_at,
                outcome=outcome,
                reason=reason,
                removed_paths=(
                    tuple(str(path.relative_to(storage_root.absolute())) for path in leftovers)
                    if outcome == "abandoned"
                    else ()
                ),
            )
        )
    return results
