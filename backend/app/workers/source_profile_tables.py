"""Record the tables a source profile approval matches in staged files."""

import logging
from functools import partial
from threading import Event
from time import monotonic
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.job_status import JobRefusal, JobState
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.refusal import LayoutRefusal
from app.db.database import DATABASE_URL
from app.models.domain import SourceProfile, SourceProfileRevision, SourceProfileRevisionState
from app.models.staged_sources import StagedSourceFile
from app.services.source_profile_tables import (
    STAGED_TABLES_KIND,
    eligible_files,
    read_candidate,
    reads_table,
    record_approved_tables,
)
from app.services.source_profiles import revision_layout
from app.services.staged_source_files import lock_staged_layouts
from app.services.upload_storage import resolve_upload_storage_dir
from app.workers import job_queue
from app.workers.attempt_updates import control_engine
from app.workers.job_backends import WORKER_STOPPED
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_queue import JobClaim, JobRefused, transact

logger = logging.getLogger(__name__)


def _live_revision(
    db: Session, claim: JobClaim, *, lock: bool = False
) -> SourceProfileRevision | None:
    query = (
        select(SourceProfileRevision)
        .join(SourceProfile, SourceProfile.id == SourceProfileRevision.profile_id)
        .where(
            SourceProfileRevision.id == UUID(claim.payload["revision_id"]),
            SourceProfileRevision.workspace_id == claim.workspace_id,
            SourceProfileRevision.state == SourceProfileRevisionState.APPROVED,
            SourceProfile.retired_at.is_(None),
        )
    )
    return db.scalar(query.with_for_update(read=True, of=SourceProfile) if lock else query)


def _scan(db: Session, claim: JobClaim) -> tuple[LayoutProfile, str, list[UUID]] | None:
    revision = _live_revision(db, claim)
    if revision is None or revision.layout_fingerprint is None:
        return None
    layout = revision_layout(revision)
    lock_staged_layouts(db, claim.workspace_id, scanning=True)
    files = eligible_files(claim.workspace_id, layout).with_only_columns(StagedSourceFile.id)
    return layout, revision.layout_fingerprint, list(db.scalars(files))


def _publish(
    db: Session, claim: JobClaim, layout: LayoutProfile, reviewed: str, matches: list[UUID]
) -> None:
    if matches and _live_revision(db, claim, lock=True) is not None:
        record_approved_tables(db, claim.workspace_id, layout, reviewed, matches)
    _finish(db, claim)


def _finish(db: Session, claim: JobClaim) -> None:
    if job_queue.finish(db, claim, JobState.SUCCEEDED) is None:
        raise JobRefused(JobRefusal.LEASE_LOST)


def _run(control: Engine, claim: JobClaim, stop: Event, deadline: float | None) -> None:
    scan = transact(control, partial(_scan, claim=claim))
    if scan is None:
        transact(control, partial(_finish, claim=claim))
        return
    layout, reviewed, candidates = scan
    root = resolve_upload_storage_dir()
    eligible = eligible_files(claim.workspace_id, layout)
    matches = []
    for file_id in candidates:
        if stop.is_set():
            raise JobRefused(WORKER_STOPPED)
        if deadline is not None and monotonic() >= deadline:
            raise JobRefused(JobRefusal.DEADLINE_EXCEEDED)
        try:
            data = transact(
                control,
                partial(
                    read_candidate, eligible=eligible, file_id=file_id, root=root, layout=layout
                ),
            )
            if data is not None and reads_table(data, layout, reviewed):
                matches.append(file_id)
        except LayoutRefusal:
            continue
    transact(
        control, partial(_publish, claim=claim, layout=layout, reviewed=reviewed, matches=matches)
    )


def run_attempt(
    claim: JobClaim,
    *,
    stop: Event,
    wall_deadline_monotonic: float | None,
    database_url: str = DATABASE_URL,
) -> None:
    """Record exact matches or release the claim for the queue's retry policy.

    Raises:
        JobRefused: The job could not run or publish under this claim.
    """
    control = control_engine(database_url, "fermplot-source-profile-tables")
    try:
        _run(control, claim, stop, wall_deadline_monotonic)
    except JobRefused:
        raise
    except Exception as exc:  # noqa: BLE001 - the queue retries failed attempts by code
        logger.exception("Could not match staged files for job %s", claim.job_id)
        raise JobRefused("internal_error") from exc
    finally:
        control.dispose()


SOURCE_PROFILE_TABLES_KIND = register_kind(
    JobKind(
        name=STAGED_TABLES_KIND,
        body=run_attempt,
        policy=FAMILY_POLICIES[STAGED_TABLES_KIND],
        retryable=frozenset({"internal_error", WORKER_STOPPED}),
        slots_per_workspace=1,
    )
)
