"""Bounded shared-volume admission and file exclusion for retained scientific evidence."""

from __future__ import annotations

import errno
import fcntl
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic, sleep
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, exists, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, assert_live_workspace_authority
from app.core.capabilities import configured_capabilities, require_capability_enabled
from app.core.clock import clock_time, transaction_time
from app.core.digests import sha256_hex
from app.db.transaction_budget import transaction_budget
from app.models.domain import (
    DataSource,
    RetainedStorageCapacity,
    ScientificBlob,
    ScientificStorageBudget,
    ScientificStorageReservation,
    StagedSourceFile,
    UploadCleanupFailure,
    UploadedFile,
)
from app.schemas.auth import Principal

if TYPE_CHECKING:
    from app.services.retained_input_files import RetainedFile

MAX_RETAINED_BYTES = 2 * 1024**3
LOCK_WAIT_SECONDS = 0.250
# New chunk installs in this process whose blob row has not committed. Such an install
# can leave a file that no ScientificBlob row names, so its reservation stays charged.
_uncommitted_chunk_installs: set[tuple[UUID, str]] = set()


class RetainedStorageError(Exception):
    """A retained write could not satisfy its measured capacity or evidence contract.

    ``detail`` carries the figures an operator needs to act, and never anything private:
    byte counts and limits only.
    """

    def __init__(self, code: str, **detail: int) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def _open_descriptor(path: Path, flags: int, mode: int = 0o600) -> int:
    try:
        return os.open(path, flags, mode)
    except OSError as exc:
        if exc.errno in {errno.EMFILE, errno.ENFILE}:
            raise RetainedStorageError("retained_descriptor_capacity") from exc
        raise


def fsync_directory(path: Path) -> None:
    """Make a directory's current entries durable."""
    descriptor = _open_descriptor(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def storage_transaction(bind: Engine | Connection) -> Iterator[Session]:
    """Open a short independent accounting transaction before domain locks."""
    if isinstance(bind, Connection) and bind.in_transaction():
        raise ValueError("retained accounting requires an independent transaction")
    with Session(bind) as db, db.begin() as transaction:
        with transaction_budget(db.connection(), timeout_ms=5000, lock_timeout_ms=250):
            yield db
            transaction.commit()


def _safe_path(path: Path, root: Path) -> Path:
    root = root.absolute()
    candidate = path.absolute()
    if not candidate.is_relative_to(root) or candidate == root:
        raise RetainedStorageError("retained_path_invalid")
    relative = candidate.relative_to(root)
    if any(part in {".", ".."} for part in relative.parts):
        raise RetainedStorageError("retained_path_invalid")
    current = root
    if root.is_symlink() or root.resolve() != root:
        raise RetainedStorageError("retained_path_invalid")
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise RetainedStorageError("retained_path_invalid")
    return candidate


@contextmanager
def _file_lock(path: Path, *, exclusive: bool, deadline: float) -> Iterator[None]:
    descriptor = _open_descriptor(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        while True:
            try:
                fcntl.flock(descriptor, operation | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if monotonic() >= deadline:
                    raise RetainedStorageError("retained_storage_busy") from None
                sleep(0.005)
        yield
    finally:
        os.close(descriptor)


@contextmanager
def retained_file_exclusion(
    storage_root: Path, paths: tuple[Path, ...] = (), *, whole_volume: bool = False
) -> Iterator[None]:
    """Exclude publication from source replacement, directory removal or volume reset.

    A source directory is the lock identity so deleting its marker or parent cannot
    evade an evidence file's lock. All writers acquire the volume lock first.
    """
    root = storage_root.absolute()
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink() or root.resolve() != root:
        raise RetainedStorageError("retained_path_invalid")
    # Root cleanup must not unlink the lock inode while a reset holds it.
    lock_name = ".fermplot-evidence-locks-" + sha256_hex(str(root).encode())
    lock_dir = _safe_path(root.parent / lock_name, root.parent)
    lock_dir.mkdir(mode=0o700, exist_ok=True)
    keys = sorted({str(_safe_path(path, root).relative_to(root).parts[0]) for path in paths})
    deadline = monotonic() + LOCK_WAIT_SECONDS
    with ExitStack() as stack:
        stack.enter_context(
            _file_lock(lock_dir / "volume", exclusive=whole_volume, deadline=deadline)
        )
        if not whole_volume:
            for key in keys:
                filename = sha256_hex(key.encode())
                stack.enter_context(
                    _file_lock(lock_dir / filename, exclusive=True, deadline=deadline)
                )
        yield


def _capacity(db: Session, storage_root: Path) -> RetainedStorageCapacity | None:
    capacity = db.scalar(
        select(RetainedStorageCapacity).where(RetainedStorageCapacity.id == 1).with_for_update()
    )
    if capacity is not None:
        if storage_root.stat().st_dev != capacity.volume_device:
            raise RetainedStorageError("retained_capacity_volume_mismatch")
    return capacity


def reserve_retained_upload(
    bind: Engine | Connection,
    *,
    workspace_id: UUID,
    request_id: UUID,
    max_bytes: int,
    storage_root: Path,
    attempt_id: UUID | None = None,
) -> UUID | None:
    """Reserve upload bytes before opening a writer on the shared retained volume.

    ``request_id`` names what the writer creates, so ``reconcile_upload_reservations``
    can find it later. A writer that admits the same target more than once passes a
    fresh ``attempt_id`` for each admission.
    """
    if type(max_bytes) is not int or not 0 < max_bytes <= MAX_RETAINED_BYTES:
        raise ValueError("upload reservation must be in 1..2GiB")
    attempt_id = request_id if attempt_id is None else attempt_id
    with storage_transaction(bind) as db:
        capacity = _capacity(db, storage_root)
        if capacity is None:
            if configured_capabilities()["responses"]:
                raise RetainedStorageError("retained_capacity_unconfigured")
            return None
        previous = db.scalar(
            select(ScientificStorageReservation)
            .where(
                ScientificStorageReservation.workspace_id == workspace_id,
                ScientificStorageReservation.request_id == request_id,
                ScientificStorageReservation.attempt_id == attempt_id,
            )
            .with_for_update()
        )
        if previous is not None:
            # An upload admission cannot prove that the original writer has closed.
            raise RetainedStorageError("retained_reservation_already_used")
        volume = os.statvfs(storage_root)
        available = volume.f_bavail * volume.f_frsize
        headroom = available - capacity.minimum_free_bytes - capacity.reserved_bytes
        if headroom < max_bytes:
            raise RetainedStorageError(
                "retained_capacity_exhausted",
                requested_bytes=max_bytes,
                available_bytes=headroom,
            )
        reservation_id = uuid4()
        db.add(
            ScientificStorageReservation(
                id=reservation_id,
                workspace_id=workspace_id,
                request_id=request_id,
                attempt_id=attempt_id,
                purpose="upload",
                byte_ceiling=max_bytes,
                remaining_bytes=max_bytes,
                state="active",
            )
        )
        capacity.reserved_bytes += max_bytes
        return reservation_id


def reserve_scientific_storage(
    bind: Engine,
    actor: Principal,
    *,
    request_id: UUID,
    attempt_id: UUID,
    max_bytes: int,
    storage_root: Path,
) -> UUID:
    """Admit one authorized scalar attempt against both measured storage allowances."""
    if type(max_bytes) is not int or not 0 < max_bytes <= MAX_RETAINED_BYTES:
        raise ValueError("scientific reservation must be in 1..2GiB")
    require_capability_enabled("responses")
    workspace_id = active_workspace(actor).id
    with retained_file_exclusion(storage_root), storage_transaction(bind) as db:
        assert_live_workspace_authority(db, actor, "scientist")
        capacity = _capacity(db, storage_root)
        budget = db.scalar(
            select(ScientificStorageBudget)
            .where(ScientificStorageBudget.workspace_id == workspace_id)
            .with_for_update()
        )
        if capacity is None or budget is None:
            raise RetainedStorageError("retained_capacity_unconfigured")
        previous = db.scalar(
            select(ScientificStorageReservation.id).where(
                ScientificStorageReservation.workspace_id == workspace_id,
                ScientificStorageReservation.request_id == request_id,
                ScientificStorageReservation.attempt_id == attempt_id,
            )
        )
        if previous is not None:
            raise RetainedStorageError("retained_reservation_already_used")
        volume = os.statvfs(storage_root)
        available = volume.f_bavail * volume.f_frsize
        volume_headroom = available - capacity.minimum_free_bytes - capacity.reserved_bytes
        workspace_headroom = (
            budget.retained_limit_bytes - budget.accounted_bytes - budget.reserved_bytes
        )
        if volume_headroom < max_bytes or workspace_headroom < max_bytes:
            raise RetainedStorageError(
                "retained_capacity_exhausted",
                requested_bytes=max_bytes,
                available_bytes=min(volume_headroom, workspace_headroom),
            )
        reservation_id = uuid4()
        db.add(
            ScientificStorageReservation(
                id=reservation_id,
                workspace_id=workspace_id,
                request_id=request_id,
                attempt_id=attempt_id,
                purpose="scalar",
                byte_ceiling=max_bytes,
                remaining_bytes=max_bytes,
                state="active",
            )
        )
        capacity.reserved_bytes += max_bytes
        budget.reserved_bytes += max_bytes
        return reservation_id


def lock_scientific_reservation(
    db: Session, workspace_id: UUID, reservation_id: UUID, *, storage_root: Path
) -> tuple[RetainedStorageCapacity, ScientificStorageBudget, ScientificStorageReservation]:
    """Lock accounting in publication order after the caller's file and authority fences."""
    capacity = _capacity(db, storage_root)
    budget = db.scalar(
        select(ScientificStorageBudget)
        .where(ScientificStorageBudget.workspace_id == workspace_id)
        .with_for_update()
    )
    reservation = db.scalar(
        select(ScientificStorageReservation)
        .where(
            ScientificStorageReservation.id == reservation_id,
            ScientificStorageReservation.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if capacity is None or budget is None or reservation is None:
        raise RetainedStorageError("retained_reservation_missing")
    if reservation.purpose != "scalar" or reservation.state != "active":
        raise RetainedStorageError("retained_reservation_inactive")
    return capacity, budget, reservation


def store_scientific_chunk(
    bind: Engine,
    actor: Principal,
    reservation_id: UUID,
    records: bytes,
    *,
    storage_root: Path,
    checkpoint: Callable[[], None],
) -> tuple[UUID, RetainedFile]:
    """Encode and durably install one chunk while its reservation protects its stored bytes."""
    from app.services.retained_input_files import (
        MAX_CHUNK_BYTES,
        encode_chunk,
        install_retained_chunk,
    )

    if not 0 < len(records) <= MAX_CHUNK_BYTES:
        raise RetainedStorageError("retained_record_limit")
    format_version, payload = encode_chunk(records)
    if len(payload) > MAX_CHUNK_BYTES:
        raise RetainedStorageError("retained_chunk_limit")
    workspace_id = active_workspace(actor).id
    namespace = storage_root / ".scientific-inputs"
    digest = sha256_hex(payload)
    with retained_file_exclusion(storage_root, (namespace,)), storage_transaction(bind) as db:
        checkpoint()
        assert_live_workspace_authority(db, actor, "scientist")
        capacity, budget, reservation = lock_scientific_reservation(
            db, workspace_id, reservation_id, storage_root=storage_root
        )
        existing = db.scalar(
            select(ScientificBlob).where(
                ScientificBlob.workspace_id == workspace_id,
                ScientificBlob.sha256 == digest,
            )
        )
        if existing is None:
            if reservation.remaining_bytes < len(payload):
                raise RetainedStorageError("retained_reservation_exhausted")
            _uncommitted_chunk_installs.add((reservation_id, digest))
        proof = install_retained_chunk(storage_root, workspace_id, payload, checkpoint=checkpoint)
        if existing is not None:
            if (
                existing.byte_length != proof.byte_length
                or existing.storage_key != proof.storage_key
            ):
                raise RetainedStorageError("retained_blob_identity_mismatch")
            return existing.id, proof
        blob_id = uuid4()
        db.add(
            ScientificBlob(
                id=blob_id,
                workspace_id=workspace_id,
                sha256=digest,
                byte_length=len(payload),
                storage_key=proof.storage_key,
                format_version=format_version,
                creating_reservation_id=reservation_id,
            )
        )
        reservation.remaining_bytes -= len(payload)
        capacity.reserved_bytes -= len(payload)
        budget.reserved_bytes -= len(payload)
        budget.accounted_bytes += len(payload)
    _uncommitted_chunk_installs.discard((reservation_id, digest))
    return blob_id, proof


def _upload_reservation(
    db: Session, reservation_id: UUID
) -> tuple[RetainedStorageCapacity, ScientificStorageReservation]:
    capacity = db.scalar(
        select(RetainedStorageCapacity).where(RetainedStorageCapacity.id == 1).with_for_update()
    )
    reservation = db.scalar(
        select(ScientificStorageReservation)
        .where(ScientificStorageReservation.id == reservation_id)
        .with_for_update()
    )
    if capacity is None or reservation is None or reservation.purpose != "upload":
        raise RetainedStorageError("retained_reservation_missing")
    return capacity, reservation


def _release_reserve(
    capacity: RetainedStorageCapacity,
    reservation: ScientificStorageReservation,
    state: str,
    budget: ScientificStorageBudget | None = None,
) -> None:
    capacity.reserved_bytes -= reservation.remaining_bytes
    if budget is not None:
        budget.reserved_bytes -= reservation.remaining_bytes
    reservation.remaining_bytes = 0
    reservation.state = state
    reservation.finished_at = clock_time()


def finish_retained_upload(
    bind: Engine | Connection,
    reservation_id: UUID | None,
    *,
    retained_paths: tuple[Path, ...],
    storage_root: Path,
) -> None:
    """Release reserve after every retained artifact and its database references commit.

    All artifacts share one admission, durability check and common exclusion. Failure
    here must never delete committed sources; the reservation keeps their charge.
    """
    if reservation_id is None:
        return
    if not 0 < len(retained_paths) <= 1024 or len(set(retained_paths)) != len(retained_paths):
        raise ValueError("upload finish requires 1..1024 distinct retained paths")
    with retained_file_exclusion(storage_root, retained_paths):
        evidence = []
        directories = set()
        for path in retained_paths:
            checked = _safe_path(path, storage_root)
            descriptor = _open_descriptor(checked, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                value = os.fstat(descriptor)
                if not stat.S_ISREG(value.st_mode):
                    raise RetainedStorageError("retained_path_invalid")
                os.fsync(descriptor)
                evidence.append(value)
                directories.add(checked.parent)
            finally:
                os.close(descriptor)
        for path in sorted(directories):
            fsync_directory(path)
        with storage_transaction(bind) as db:
            capacity, reservation = _upload_reservation(db, reservation_id)
            if (
                any(value.st_dev != capacity.volume_device for value in evidence)
                or sum(value.st_size for value in evidence) > reservation.byte_ceiling
            ):
                raise RetainedStorageError("retained_reservation_exceeded")
            if reservation.state == "published":
                return
            if reservation.state != "active":
                raise RetainedStorageError("retained_reservation_mismatch")
            _release_reserve(capacity, reservation, "published")


def abandon_retained_upload(
    bind: Engine | Connection,
    reservation_id: UUID | None,
    *,
    cleaned_paths: tuple[Path, ...] | None = None,
    storage_root: Path,
) -> None:
    """Release a failed upload only after its closed writer's files are proven absent.

    None means unknown cleanup and deliberately retains the full charge. An empty
    tuple is the caller's assertion that no writer path was ever created.
    """
    if reservation_id is None or cleaned_paths is None:
        return
    if len(cleaned_paths) > 1024:
        raise ValueError("too many upload cleanup paths")
    with retained_file_exclusion(storage_root, cleaned_paths):
        with storage_transaction(bind) as db:
            capacity, reservation = _upload_reservation(db, reservation_id)
            if reservation.state == "abandoned":
                return
            if reservation.state != "active":
                raise RetainedStorageError("retained_reservation_mismatch")
            for path in cleaned_paths:
                if _safe_path(path, storage_root).exists():
                    raise RetainedStorageError("retained_cleanup_incomplete")
            _refuse_referenced_paths(db, cleaned_paths, storage_root)
            _release_reserve(capacity, reservation, "abandoned")


def _refuse_referenced_paths(db: Session, paths: tuple[Path, ...], storage_root: Path) -> None:
    """Refuse when an uploaded-file row names any of the paths.

    Historical rows store the absolute path of the process that recorded them, which may
    mount the root elsewhere, so an absolute recorded path ending in ``/<relative path>``
    counts too.
    """
    root = storage_root.absolute()
    relative = [str(_safe_path(path, storage_root).relative_to(root)) for path in paths]
    if not relative:
        return
    recorded = (
        UploadedFile.file_path,
        UploadedFile.upload_metadata["synthetic_truth_path"].astext,
    )
    exact = [*relative, *(str(root / path) for path in relative)]
    conditions = [column.in_(exact) for column in recorded] + [
        column.startswith("/") & column.endswith("/" + path, autoescape=True)
        for column in recorded
        for path in relative
    ]
    if db.scalar(select(UploadedFile.id).where(or_(*conditions)).limit(1)) is not None:
        raise RetainedStorageError("retained_cleanup_referenced")


UPLOAD_RECONCILE_BATCH = 1000


@dataclass(frozen=True)
class ReservationReconciliation:
    """What reconciliation did, or in a dry run would do, with one stale reservation.

    ``reason`` is set only for ``needs_operator``: why the reservation keeps its charge.
    ``removed_paths`` lists, relative to the storage root, what the reconciliation removes
    before it settles: the files and directories a row-less writer left before an
    ``abandoned``, or the staged copy a promotion left before a ``published``.
    """

    purpose: Literal["upload", "scalar"]
    reservation_id: UUID
    workspace_id: UUID
    request_id: UUID
    byte_ceiling: int
    created_at: datetime
    outcome: Literal["published", "abandoned", "needs_operator"]
    reason: str | None = None
    removed_paths: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        purpose: Literal["upload", "scalar"],
        reservation: ScientificStorageReservation,
        outcome: Literal["published", "abandoned", "needs_operator"],
        reason: str | None,
        leftovers: tuple[Path, ...],
        storage_root: Path,
    ) -> ReservationReconciliation:
        """Report one reservation; leftovers count as removed only when it was settled."""
        root = storage_root.absolute()
        return cls(
            purpose=purpose,
            reservation_id=reservation.id,
            workspace_id=reservation.workspace_id,
            request_id=reservation.request_id,
            byte_ceiling=reservation.byte_ceiling,
            created_at=reservation.created_at,
            outcome=outcome,
            reason=reason,
            removed_paths=(
                tuple(str(path.absolute().relative_to(root)) for path in leftovers)
                if outcome != "needs_operator"
                else ()
            ),
        )


def _row_less_writer_leftovers(storage_root: Path, request: str) -> tuple[Path, ...] | None:
    """Return what an upload writer left for ``request``, files first.

    An upload writer creates only regular files directly inside ``<request>/`` and staged
    ``<request>_*`` files at the root. None means something there is not plainly its own,
    such as the corpus loader's ``.fermplot-source.json`` marker or any other dotfile, a
    symlink or a nested directory, so nothing may be removed.
    """
    files: list[Path] = []
    directories: list[Path] = []
    directory = storage_root / request
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        return None
    if directory.exists():
        for entry in directory.iterdir():
            if entry.name.startswith(".") or entry.is_symlink() or not entry.is_file():
                return None
            files.append(entry)
        directories.append(directory)
    for entry in storage_root.glob(f"{request}_*"):
        if entry.is_symlink() or not entry.is_file():
            return None
        files.append(entry)
    return (*files, *directories)


def _refuse_owned_leftovers(
    db: Session, request_id: UUID, leftovers: tuple[Path, ...], storage_root: Path
) -> None:
    """Refuse removal when the database names an owner for a row-less writer's leftovers.

    An uploaded file, a corpus data source or a staged source file with the request's id
    owns its directory in any workspace, and a row naming one of the paths owns that path.
    """
    for model in (UploadedFile, DataSource, StagedSourceFile):
        if db.scalar(select(model.id).where(model.id == request_id).limit(1)) is not None:
            raise RetainedStorageError("retained_cleanup_referenced")
    _refuse_referenced_paths(db, leftovers, storage_root)


def remove_row_less_leftovers(
    bind: Engine,
    leftovers: tuple[Path, ...],
    storage_root: Path,
    refuse_owned: Callable[[Session], None],
) -> None:
    """Delete a row-less writer's leftovers after ``refuse_owned`` re-checks that nothing owns them.

    Every retained writer holds the volume lock shared while it writes and commits, so
    holding it exclusively means no writer can commit a row for these paths between the
    check and the deletion. A live writer makes this refuse with ``retained_storage_busy``.
    """
    with retained_file_exclusion(storage_root, whole_volume=True):
        with Session(bind) as db:
            refuse_owned(db)
        try:
            for path in leftovers:
                checked = _safe_path(path, storage_root)
                if checked.is_dir():
                    checked.rmdir()
                else:
                    checked.unlink()
            for directory in sorted({path.parent for path in leftovers} - set(leftovers)):
                fsync_directory(directory)
        except OSError as exc:
            raise RetainedStorageError("retained_cleanup_incomplete") from exc


def staged_copy_path(storage_root: Path, request_id: UUID) -> Path:
    """Return where a staged source file's bytes live, named by its reservation's request id."""
    return storage_root / f"{request_id}_staged"


def remove_staged_copy(storage_root: Path, path: Path) -> None:
    """Unlink a promoted upload's staged copy under its file lock and make the removal durable.

    Raises:
        RetainedStorageError: ``retained_cleanup_incomplete`` when the copy could not be
            removed, or the exclusion's own code.
    """
    with retained_file_exclusion(storage_root, (path,)):
        try:
            _safe_path(path, storage_root).unlink(missing_ok=True)
            fsync_directory(path.parent)
        except OSError as exc:
            raise RetainedStorageError("retained_cleanup_incomplete") from exc


def record_failed_cleanup(db: Session, workspace_id: UUID, request_id: UUID, path: str) -> None:
    """Record a root-relative path an upload writer failed to unlink on its request's reservation.

    A request that reserved nothing, because no capacity is configured, records nothing.
    """
    reservations = select(
        ScientificStorageReservation.id, ScientificStorageReservation.workspace_id, literal(path)
    ).where(
        ScientificStorageReservation.workspace_id == workspace_id,
        ScientificStorageReservation.request_id == request_id,
        ScientificStorageReservation.purpose == "upload",
    )
    db.execute(
        insert(UploadCleanupFailure)
        .from_select(["reservation_id", "workspace_id", "path"], reservations)
        .on_conflict_do_nothing()
    )


def _plan_upload_reconciliation(
    db: Session, reservation: ScientificStorageReservation, storage_root: Path
) -> tuple[
    Literal["published", "abandoned", "needs_operator"],
    str | None,
    tuple[Path, ...],
    tuple[Path, ...],
]:
    """Trace a reservation to its writer's files through the identity it reserved with.

    Uploads reserve with their ``UploadedFile`` id; the corpus
    loader reserves with its source directory's name. A row means the writer committed,
    so its files are published, once the staged copy a promotion of the request's staged
    file left is removed. Without one, the files the writer left in its own paths
    are removed when nothing in the database owns them, and every path the writer could
    have left must then be absent before the reserve is released. The last element is
    what the removal deletes.
    """
    uploaded = db.scalar(
        select(UploadedFile).where(
            UploadedFile.id == reservation.request_id,
            UploadedFile.workspace_id == reservation.workspace_id,
        )
    )
    if uploaded is not None:
        stored = (
            uploaded.file_path,
            (uploaded.upload_metadata or {}).get("synthetic_truth_path"),
        )
        paths = tuple(storage_root / path for path in stored if path)
        if not paths or not all(path.is_file() for path in paths):
            return "needs_operator", "retained_file_missing", (), ()
        staged = staged_copy_path(storage_root, reservation.request_id)
        if staged.is_symlink() or (staged.exists() and not staged.is_file()):
            return "needs_operator", "writer_files_present", (), ()
        return "published", None, paths, (staged,) if staged.exists() else ()
    request = str(reservation.request_id)
    failed_cleanups = db.scalars(
        select(UploadCleanupFailure.path).where(
            UploadCleanupFailure.reservation_id == reservation.id
        )
    ).all()
    leftovers = _row_less_writer_leftovers(storage_root, request)
    failed = tuple(storage_root / path for path in failed_cleanups)
    if leftovers is None or any(
        (path.exists() or path.is_symlink()) and path not in leftovers for path in failed
    ):
        return "needs_operator", "writer_files_present", (), ()
    writer_paths = tuple(
        dict.fromkeys(
            (
                *leftovers,
                storage_root / request,
                *failed,
            )
        )
    )
    if len(writer_paths) > 1024:
        return "needs_operator", "writer_files_present", (), ()
    if leftovers:
        try:
            _refuse_owned_leftovers(db, reservation.request_id, leftovers, storage_root)
        except RetainedStorageError as exc:
            return "needs_operator", exc.code, (), ()
    return "abandoned", None, writer_paths, leftovers


def reconcile_upload_reservations(
    bind: Engine, *, storage_root: Path, older_than: timedelta, apply: bool
) -> list[ReservationReconciliation]:
    """Publish or abandon active upload reservations whose finish or abandon never ran.

    Only reservations older than ``older_than`` are considered, so their writers have
    closed, and none a staged source file holds, whose own expiry releases it. An abandon
    first removes the files a row-less writer left in its own paths, and a publish the
    staged copy a promotion left. A dry run reports the same outcomes and paths without
    changing anything. A refusal from the removal or the release leaves the reservation
    for the operator, and the next run retries it.
    """
    with Session(bind) as db:
        reservations = db.scalars(
            select(ScientificStorageReservation)
            .where(
                ScientificStorageReservation.purpose == "upload",
                ScientificStorageReservation.state == "active",
                ScientificStorageReservation.created_at < transaction_time() - older_than,
                ~exists().where(StagedSourceFile.reservation_id == ScientificStorageReservation.id),
            )
            .order_by(ScientificStorageReservation.created_at)
            .limit(UPLOAD_RECONCILE_BATCH)
        ).all()
        planned = [
            (reservation, *_plan_upload_reconciliation(db, reservation, storage_root))
            for reservation in reservations
        ]
    results = []
    for reservation, outcome, reason, paths, leftovers in planned:
        if apply and outcome != "needs_operator":
            try:
                if outcome == "published":
                    for staged in leftovers:
                        remove_staged_copy(storage_root, staged)
                    finish_retained_upload(
                        bind, reservation.id, retained_paths=paths, storage_root=storage_root
                    )
                else:
                    if leftovers:
                        remove_row_less_leftovers(
                            bind,
                            leftovers,
                            storage_root,
                            lambda db, request_id=reservation.request_id, leftovers=leftovers: (
                                _refuse_owned_leftovers(db, request_id, leftovers, storage_root)
                            ),
                        )
                    abandon_retained_upload(
                        bind, reservation.id, cleaned_paths=paths, storage_root=storage_root
                    )
            except RetainedStorageError as exc:
                outcome, reason = "needs_operator", exc.code
        results.append(
            ReservationReconciliation.of(
                "upload", reservation, outcome, reason, leftovers, storage_root
            )
        )
    return results


def abandon_scientific_reservation(
    bind: Engine,
    workspace_id: UUID,
    reservation_id: UUID,
    *,
    storage_root: Path,
) -> None:
    """Release a failed scalar attempt's unwritten reserve unless a chunk install is unsettled.

    Call it from the process that ran the attempt, after its publication exclusion has
    ended. Blobs the attempt committed keep their accounted bytes. A new chunk whose row
    did not commit may have left a file no row names, so that reservation keeps its
    charge until ``reconcile_scalar_reservations`` settles it.
    """
    if any(marked == reservation_id for marked, _ in _uncommitted_chunk_installs):
        return
    release_scientific_reserve(bind, workspace_id, reservation_id, storage_root=storage_root)


def release_scientific_reserve(
    bind: Engine, workspace_id: UUID, reservation_id: UUID, *, storage_root: Path
) -> None:
    """Abandon an active scalar reservation, returning only its unwritten reserve.

    It takes the locks ``store_scientific_chunk`` holds, so it cannot interleave with a
    chunk write, and a later write finds the reservation inactive.
    """
    namespace = storage_root / ".scientific-inputs"
    with retained_file_exclusion(storage_root, (namespace,)), storage_transaction(bind) as db:
        capacity, budget, reservation = lock_scientific_reservation(
            db, workspace_id, reservation_id, storage_root=storage_root
        )
        _release_reserve(capacity, reservation, "abandoned", budget)


def assert_retained_paths_unpinned(
    db: Session, *, storage_root: Path, paths: tuple[Path, ...]
) -> None:
    """Refuse removal or replacement of retained evidence under caller-owned exclusion."""
    from app.models.domain import ScientificBlob, ScientificManifestSource

    if not paths or len(paths) > 1024:
        raise ValueError("pin checking needs 1..1024 bounded paths")
    keys = [
        str(_safe_path(path, storage_root).relative_to(storage_root.absolute())) for path in paths
    ]
    for model in (ScientificManifestSource, ScientificBlob):
        conditions = [
            (model.storage_key == key) | model.storage_key.startswith(key + "/", autoescape=True)
            for key in keys
        ]
        if db.scalar(select(model.storage_key).where(or_(*conditions)).limit(1)) is not None:
            raise RetainedStorageError("retained_evidence_pinned")


def assert_no_retained_evidence(db: Session, *, workspace_id: UUID | None = None) -> None:
    """Refuse destructive resets while retained graphs or uncertain scalar bytes exist.

    The caller holds source/volume exclusion before this query and through any database
    drop or directory cleanup. Inspection must precede destructive database operations.
    """
    from app.models.domain import ScientificBlob, ScientificInputManifest

    for model in (ScientificInputManifest, ScientificBlob, ScientificStorageReservation):
        statement = select(model.id)
        if workspace_id is not None:
            statement = statement.where(model.workspace_id == workspace_id)
        if model is ScientificStorageReservation:
            statement = statement.where(model.purpose == "scalar", model.remaining_bytes > 0)
        if db.scalar(statement.limit(1)) is not None:
            raise RetainedStorageError("retained_evidence_pinned")
