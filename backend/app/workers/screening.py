"""Claim, publish and fence one screening import batch at a time.

The claim commits before the publication starts, so a second worker skips the batch;
the publication is its own transaction, so a refusal rolls back every scientific row
and only the attempt and batch control state is written afterwards.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.domain import (
    ScreeningImportAttempt,
    ScreeningImportBatch,
    ScreeningImportState,
)
from app.services.screening_publish import ScreeningPublicationError, publish_batch

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
LEASE_SECONDS = 300
RETRY_BACKOFF_SECONDS = 30
EXHAUSTED_FAILURE_CODE = "attempts_exhausted"
LEASE_EXPIRED_OUTCOME = "reclaimed"


@dataclass(frozen=True)
class PublicationOutcome:
    """What one claimed batch did, for an operator and for the tests that assert it."""

    batch_id: UUID
    state: str
    failure_code: str | None = None
    result_digest: str | None = None


class ScreeningImportWorker:
    """One worker process's view of the screening publication queue."""

    def __init__(self, db: Session, *, worker_id: str = "screening-worker") -> None:
        self._db = db
        self._worker_id = worker_id

    def claim_next(self) -> tuple[ScreeningImportBatch, ScreeningImportAttempt] | None:
        """Claim the oldest admitted batch with a fresh token, committing the claim.

        Returns None when nothing is admitted or every admitted batch is already claimed.
        """
        batch = self._db.execute(
            select(ScreeningImportBatch)
            .where(
                ScreeningImportBatch.state == ScreeningImportState.QUEUED.value,
                ScreeningImportBatch.available_at <= func.now(),
            )
            .order_by(ScreeningImportBatch.available_at)
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if batch is None:
            self._db.rollback()
            return None
        number = (
            self._db.execute(
                select(func.coalesce(func.max(ScreeningImportAttempt.attempt_number), 0)).where(
                    ScreeningImportAttempt.batch_id == batch.id,
                    ScreeningImportAttempt.receipt_id == batch.receipt_id,
                )
            ).scalar_one()
            + 1
        )
        if number > MAX_ATTEMPTS:
            self._fail(batch, EXHAUSTED_FAILURE_CODE, {"attempts": MAX_ATTEMPTS})
            self._db.commit()
            return None
        now = datetime.now(timezone.utc)
        attempt = ScreeningImportAttempt(
            id=uuid4(),
            workspace_id=batch.workspace_id,
            batch_id=batch.id,
            attempt_number=number,
            receipt_id=batch.receipt_id,
            token=uuid4(),
            lease_owner=self._worker_id,
            claimed_at=now,
            lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
            heartbeat_at=now,
        )
        self._db.add(attempt)
        batch.state = ScreeningImportState.RUNNING.value
        batch.control_revision += 1
        self._db.commit()
        return batch, attempt

    def run_once(self) -> PublicationOutcome | None:
        """Publish one admitted batch, or return None when the queue is empty."""
        claimed = self.claim_next()
        if claimed is None:
            return None
        batch, attempt = claimed
        batch_id = batch.id
        try:
            publish_batch(self._db, batch, attempt)
            digest = batch.result_digest
            self._db.commit()
        except ScreeningPublicationError as error:
            self._db.rollback()
            return self._record_refusal(batch_id, attempt.id, error)
        except Exception:
            self._db.rollback()
            self._record_refusal(
                batch_id,
                attempt.id,
                ScreeningPublicationError("publication_failed", "The publication did not commit"),
            )
            raise
        return PublicationOutcome(
            batch_id=batch_id,
            state=ScreeningImportState.PUBLISHED.value,
            result_digest=digest,
        )

    def _record_refusal(
        self, batch_id: UUID, attempt_id: UUID, error: ScreeningPublicationError
    ) -> PublicationOutcome:
        """Write only operational failure state, after the scientific rows are gone."""
        batch = self._db.get(ScreeningImportBatch, batch_id)
        attempt = self._db.get(ScreeningImportAttempt, attempt_id)
        now = datetime.now(timezone.utc)
        if attempt is not None and attempt.released_at is None:
            attempt.released_at = now
            attempt.outcome = "failed"
            attempt.failure_code = error.code
        if batch is None or batch.state != ScreeningImportState.RUNNING:
            self._db.commit()
            return PublicationOutcome(batch_id, "unknown", failure_code=error.code)
        retryable = not error.permanent and attempt is not None and (
            attempt.attempt_number < MAX_ATTEMPTS
        )
        if retryable:
            batch.state = ScreeningImportState.QUEUED.value
            batch.available_at = now + timedelta(seconds=RETRY_BACKOFF_SECONDS)
            batch.control_revision += 1
            self._db.commit()
            logger.warning(
                "Screening import %s attempt %s failed with %s; requeued",
                batch_id,
                attempt.attempt_number,
                error.code,
            )
            return PublicationOutcome(batch_id, batch.state, failure_code=error.code)
        self._fail(batch, error.code, error.detail)
        self._db.commit()
        return PublicationOutcome(batch_id, batch.state, failure_code=error.code)

    def _fail(self, batch: ScreeningImportBatch, code: str, detail: dict | None) -> None:
        batch.state = ScreeningImportState.FAILED.value
        batch.failure_code = code
        batch.failure_detail = detail
        batch.control_revision += 1

    def reap_expired_leases(self) -> int:
        """Return batches whose worker stopped renewing to the queue, without writing science."""
        now = datetime.now(timezone.utc)
        expired = self._db.execute(
            select(ScreeningImportAttempt)
            .where(
                ScreeningImportAttempt.released_at.is_(None),
                ScreeningImportAttempt.lease_expires_at <= now,
            )
            .with_for_update(skip_locked=True)
        ).scalars().all()
        for attempt in expired:
            attempt.released_at = now
            attempt.outcome = LEASE_EXPIRED_OUTCOME
            self._db.execute(
                update(ScreeningImportBatch)
                .where(
                    ScreeningImportBatch.id == attempt.batch_id,
                    ScreeningImportBatch.state == ScreeningImportState.RUNNING.value,
                )
                .values(
                    state=(
                        ScreeningImportState.QUEUED.value
                        if attempt.attempt_number < MAX_ATTEMPTS
                        else ScreeningImportState.FAILED.value
                    ),
                    failure_code=(
                        None if attempt.attempt_number < MAX_ATTEMPTS else EXHAUSTED_FAILURE_CODE
                    ),
                    control_revision=ScreeningImportBatch.control_revision + 1,
                )
            )
        self._db.commit()
        return len(expired)
