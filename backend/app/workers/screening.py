"""Claim, publish and fence one screening import batch at a time.

The claim commits before the publication starts, so a second worker skips the batch;
the publication is its own transaction, so a refusal rolls back every scientific row
and only the attempt and batch control state is written afterwards.
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import clock_time, database_now, transaction_time
from app.core.attempt_policies import FAMILY_POLICIES, FamilyPolicy, decide
from app.core.capabilities import configured_capabilities
from app.models.domain import (
    ScreeningImportAttempt,
    ScreeningImportBatch,
    ScreeningImportState,
)
from app.services.attempt_lease import bound_lease_session
from app.services.screening_publish import ScreeningPublicationError, publish_batch
from app.workers.thread_death import WORKER_FATAL_EXIT_CODE

logger = logging.getLogger(__name__)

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

    def __init__(
        self,
        db: Session,
        *,
        worker_id: str = "screening-worker",
        policy: FamilyPolicy = FAMILY_POLICIES["screening"],
    ) -> None:
        self._db = db
        self._worker_id = worker_id
        self._policy = policy
        self._heartbeat_session_factory = sessionmaker(bind=db.get_bind())

    def claim_next(
        self,
    ) -> tuple[ScreeningImportBatch, ScreeningImportAttempt] | PublicationOutcome | None:
        """Claim the oldest admitted batch with a fresh token, committing the claim.

        Return a failure outcome for exhausted work and None only for an empty queue.
        """
        batch = self._db.execute(
            select(ScreeningImportBatch)
            .where(
                ScreeningImportBatch.state == ScreeningImportState.QUEUED.value,
                ScreeningImportBatch.available_at <= transaction_time(),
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
        if number > self._policy.max_attempts:
            self._fail(batch, EXHAUSTED_FAILURE_CODE, {"attempts": self._policy.max_attempts})
            self._db.commit()
            return PublicationOutcome(batch.id, batch.state, EXHAUSTED_FAILURE_CODE)
        now = database_now(self._db)
        attempt = ScreeningImportAttempt(
            id=uuid4(),
            workspace_id=batch.workspace_id,
            batch_id=batch.id,
            attempt_number=number,
            receipt_id=batch.receipt_id,
            token=uuid4(),
            lease_owner=self._worker_id,
            claimed_at=now,
            lease_expires_at=now + timedelta(seconds=self._policy.lease_seconds),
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
        if claimed is None or isinstance(claimed, PublicationOutcome):
            return claimed
        batch, attempt = claimed
        batch_id, attempt_id, token = batch.id, attempt.id, attempt.token
        try:
            with self._lease_heartbeat(attempt_id, token):
                publish_batch(self._db, batch, attempt)
                digest = batch.result_digest
                self._db.commit()
        except ScreeningPublicationError as error:
            self._db.rollback()
            return self._record_refusal(batch_id, attempt_id, token, error)
        except Exception:
            self._db.rollback()
            self._record_refusal(
                batch_id,
                attempt_id,
                token,
                ScreeningPublicationError("publication_failed", "The publication did not commit"),
            )
            raise
        return PublicationOutcome(
            batch_id=batch_id,
            state=ScreeningImportState.PUBLISHED.value,
            result_digest=digest,
        )

    def _record_refusal(
        self, batch_id: UUID, attempt_id: UUID, token: UUID, error: ScreeningPublicationError
    ) -> PublicationOutcome:
        """Write only operational failure state, after the scientific rows are gone."""
        batch = self._db.execute(
            select(ScreeningImportBatch).where(ScreeningImportBatch.id == batch_id)
            .with_for_update().execution_options(populate_existing=True)
        ).scalar_one()
        attempt = self._db.execute(
            select(ScreeningImportAttempt).where(
                ScreeningImportAttempt.id == attempt_id,
                ScreeningImportAttempt.batch_id == batch_id,
                ScreeningImportAttempt.receipt_id == batch.receipt_id,
                ScreeningImportAttempt.token == token,
                ScreeningImportAttempt.released_at.is_(None),
                ScreeningImportAttempt.lease_expires_at > clock_time(),
            ).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if attempt is None or batch.state != ScreeningImportState.RUNNING:
            state = batch.state
            self._db.rollback()
            return PublicationOutcome(batch_id, state, failure_code=error.code)
        now = database_now(self._db)
        attempt.released_at = now
        attempt.outcome = "failed"
        attempt.failure_code = error.code
        delay = decide(self._policy, attempt.attempt_number, retryable=not error.permanent)
        if delay is not None:
            batch.state = ScreeningImportState.QUEUED.value
            batch.available_at = now + timedelta(seconds=delay)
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
        batches = self._db.execute(
            select(ScreeningImportBatch).where(
                ScreeningImportBatch.state == ScreeningImportState.RUNNING.value,
                select(ScreeningImportAttempt.id).where(
                    ScreeningImportAttempt.batch_id == ScreeningImportBatch.id,
                    ScreeningImportAttempt.released_at.is_(None),
                    ScreeningImportAttempt.lease_expires_at <= clock_time(),
                ).exists(),
            ).order_by(ScreeningImportBatch.id).with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).scalars().all()
        reclaimed = 0
        for batch in batches:
            attempt = self._db.execute(
                select(ScreeningImportAttempt).where(
                    ScreeningImportAttempt.batch_id == batch.id,
                    ScreeningImportAttempt.receipt_id == batch.receipt_id,
                    ScreeningImportAttempt.released_at.is_(None),
                    ScreeningImportAttempt.lease_expires_at <= clock_time(),
                ).with_for_update().execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if attempt is None:
                continue
            now = database_now(self._db)
            attempt.released_at = now
            attempt.outcome = LEASE_EXPIRED_OUTCOME
            if decide(self._policy, attempt.attempt_number) is not None:
                batch.state = ScreeningImportState.QUEUED.value
                batch.available_at = now
                batch.control_revision += 1
            else:
                self._fail(batch, EXHAUSTED_FAILURE_CODE, {"attempts": self._policy.max_attempts})
            reclaimed += 1
        self._db.commit()
        return reclaimed

    def renew_lease(self, attempt_id: UUID, token: UUID) -> bool:
        """Extend only an unexpired current token through an independent transaction."""
        with self._heartbeat_session_factory() as db:
            bound_lease_session(db)
            renewed = db.execute(
                update(ScreeningImportAttempt).where(
                    ScreeningImportAttempt.id == attempt_id,
                    ScreeningImportAttempt.token == token,
                    ScreeningImportAttempt.released_at.is_(None),
                    ScreeningImportAttempt.lease_expires_at > clock_time(),
                ).values(
                    heartbeat_at=clock_time(),
                    lease_expires_at=clock_time()
                    + timedelta(seconds=self._policy.lease_seconds),
                )
            )
            db.commit()
            return renewed.rowcount == 1

    @contextmanager
    def _lease_heartbeat(self, attempt_id: UUID, token: UUID):
        stopped = threading.Event()

        def renew() -> None:
            while not stopped.wait(self._policy.heartbeat_seconds):
                try:
                    if not self.renew_lease(attempt_id, token):
                        return
                except Exception:
                    logger.critical(
                        "Screening heartbeat failed for attempt %s", attempt_id, exc_info=True
                    )
                    os._exit(WORKER_FATAL_EXIT_CODE)

        thread = threading.Thread(target=renew, name=f"screening-heartbeat-{attempt_id}")
        thread.start()
        try:
            yield
        finally:
            stopped.set()
            thread.join()


    def run_until_stopped(self, stopping: threading.Event, *, poll_seconds: float = 5.0) -> None:
        """Reap and publish admitted imports while screening is enabled, until shutdown."""
        while not stopping.is_set():
            try:
                if configured_capabilities()["screening"]:
                    self.reap_expired_leases()
                    if self.run_once() is not None:
                        continue
            except Exception:
                logger.exception("Screening import worker attempt failed")
                self._db.rollback()
            stopping.wait(poll_seconds)
