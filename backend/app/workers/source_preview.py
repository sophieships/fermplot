"""Inspect staged bytes or preview a layout under a fenced unified worker claim."""

import json
import logging
from concurrent.futures import CancelledError
from threading import Event

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.core.job_status import JobRefusal, JobState
from app.core.layout_profile import DELIMITED_EXTENSIONS, LayoutRefusal, parse_profile
from app.db.database import ScientificReadUnavailable, engine
from app.kernel.refusals import NotVisible, Refusal
from app.models.domain import Job, SourcePreviewJob, StagedSourceFile
from app.schemas.source_files import SourceFilePreviewRequest, SpecifiedSchemaRequest
from app.services.initiating_authority import initiating_workspace_is_authorized
from app.services.source_file_inspection import inspect_staged_file, series_listing
from app.services.source_file_preview import read_staged_file
from app.services.source_preview_jobs import SOURCE_PREVIEW, VERSIONS
from app.services.specified_schema import review_schema
from app.services.staged_source_files import visible_staged_file
from app.services.upload_storage import resolve_upload_path
from app.workers import job_queue
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_queue import JobClaim, JobRefused, transact

logger = logging.getLogger(__name__)


def _subject(db: Session, claim: JobClaim) -> SourcePreviewJob:
    job = job_queue.publishable(db, claim)
    if not initiating_workspace_is_authorized(db, job, "technician"):
        raise JobRefused("authority_revoked")
    subject = db.get(SourcePreviewJob, claim.job_id)
    if subject is None:
        raise JobRefused("source_file_missing")
    return subject


def _read(db: Session, claim: JobClaim, stop: Event) -> tuple[str, str | None]:
    subject = _subject(db, claim)
    row = visible_staged_file(db, claim.workspace_id, subject.source_file_id)
    body = json.loads(subject.request)
    if body.pop("versions") != VERSIONS:
        raise JobRefused("source_preview_failed")
    db.expunge(row)
    db.rollback()
    path = resolve_upload_path(row.file_path)
    if not path.is_file():
        raise JobRefused("source_file_missing")
    if "layout_profile" in body:
        request = SourceFilePreviewRequest.model_validate(body)
        layout = parse_profile(canonical_bytes(request.layout_profile, ASCII_COMPACT_FINITE))
        read = read_staged_file(
            db, row, path, layout, request.timezone, request.channels, stop=stop
        )
        return read.preview.model_dump_json(), canonical_bytes(
            read.layout_signature, ASCII_COMPACT_FINITE
        ).decode()
    if "series" in body:
        layout = parse_profile(canonical_bytes(body["series"], ASCII_COMPACT_FINITE))
        return series_listing(row, path, layout, body.get("read"), stop).model_dump_json(), None
    if "corrections" in body:
        review = review_schema(
            db, row, path, SpecifiedSchemaRequest.model_validate(body), stop=stop
        )
        return review.model_dump_json(), None
    inspection = inspect_staged_file(db, row, path, stop=stop, **body)
    return inspection.model_dump_json(), None


def run_attempt(claim: JobClaim, *, stop: Event, wall_deadline_monotonic: float | None) -> None:
    def publish(db: Session) -> None:
        subject = _subject(db, claim)
        visible_staged_file(db, claim.workspace_id, subject.source_file_id)
        subject.result, subject.layout_signature = result
        db.flush()
        if job_queue.finish(db, claim, JobState.SUCCEEDED) is None:
            raise JobRefused(JobRefusal.LEASE_LOST)

    try:
        with Session(engine) as db:
            try:
                result = _read(db, claim, stop)
            except LayoutRefusal as exc:
                detail = {"code": exc.code, "message": str(exc), **exc.context}
                result = (
                    canonical_bytes(
                        {"kind": "invalid", "error": detail}, ASCII_COMPACT_FINITE
                    ).decode(),
                    None,
                )
            except ScientificReadUnavailable as exc:
                raise JobRefused("scientific_read_unavailable") from exc
            except NotVisible as exc:
                raise JobRefused("source_file_missing") from exc
            except Refusal as exc:
                result = (
                    canonical_bytes(
                        {"kind": exc.kind, "error": exc.detail}, ASCII_COMPACT_FINITE
                    ).decode(),
                    None,
                )
        if stop.is_set():
            raise JobRefused(JobRefusal.CANCELLED)
        transact(engine, publish)
    except JobRefused:
        raise
    except CancelledError as exc:
        raise JobRefused(JobRefusal.CANCELLED) from exc
    except FileNotFoundError as exc:
        raise JobRefused("source_file_missing") from exc
    except Exception as exc:  # A failed job must not end the worker loop.
        logger.exception("Source preview %s failed", claim.job_id)
        raise JobRefused("source_preview_failed") from exc


def small_file(db: Session, job: Job) -> bool:
    row = db.scalar(
        select(StagedSourceFile)
        .join(SourcePreviewJob, SourcePreviewJob.source_file_id == StagedSourceFile.id)
        .where(SourcePreviewJob.id == job.id)
    )
    return (
        row is not None
        and row.size_bytes <= 512 * 1024
        and row.original_name.lower().endswith(DELIMITED_EXTENSIONS)
    )


SOURCE_PREVIEW_KIND = register_kind(
    JobKind(
        name=SOURCE_PREVIEW,
        body=run_attempt,
        policy=FAMILY_POLICIES[SOURCE_PREVIEW],
        slots_per_workspace=1,
        poll_seconds=1,
    )
)
