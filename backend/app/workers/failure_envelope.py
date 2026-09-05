"""The failure state a worker attempt carries across its rollback.

The pipeline records why a step failed with `flush()` only, so the rollback that
discards the attempt's scientific rows discards that record too. An attempt
captures this envelope from the in-memory job before it rolls back and writes the
envelope afterwards, which is the only way the stable code, the failing step and
the safe context survive to the API (#650).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models.domain import IngestionJob
from app.services.audit_snapshots import (
    UNCLASSIFIED_FAILURE_CODE,
    WorkerFailureSnapshot,
    worker_failure_snapshot,
)
from app.services.curation_errors import CodedCurationError
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.workers.retry_policy import RetryPolicy, policy_for

# Names of the server's own filesystem, not of anything the uploader chose. The
# API strips the same two keys from public step details.
_PRIVATE_CONTEXT_KEYS = frozenset({"file_path", "checksum"})

# The envelope's own keys inside `error_detail`; everything else there is context
# the failing step supplied.
_ENVELOPE_KEYS = frozenset({"code", "step", "message", "worker_failure"})


@dataclass(frozen=True)
class FailureEnvelope:
    """One attempt's sanitized failure state, independent of any session."""

    code: str
    message: str
    step: str | None
    context: dict[str, Any]
    job_id: str
    data_source_id: str
    attempt: int
    error_type: str
    internal_message: str

    @property
    def policy(self) -> RetryPolicy:
        """Return what this failure code allows the worker and an operator to do."""
        return policy_for(self.code)

    def worker_failure(self, job: IngestionJob, exc: Exception) -> WorkerFailureSnapshot:
        """Build the audit-shaped worker failure payload for this envelope."""
        return worker_failure_snapshot(job, exc, code=self.code, message=self.message)

    def as_error_detail(self, job: IngestionJob, exc: Exception) -> dict[str, Any]:
        """Build the durable `IngestionJob.error_detail` for this failure."""
        return {
            "code": self.code,
            "step": self.step,
            "message": self.message,
            **self.context,
            "worker_failure": self.worker_failure(job, exc),
        }


def capture_failure_envelope(
    job: IngestionJob,
    exc: Exception,
    *,
    attempt: int,
) -> FailureEnvelope:
    """Read one attempt's failure state off the in-memory job before any rollback."""
    detail = job.error_detail if isinstance(job.error_detail, dict) else {}
    code = detail.get("code")
    step = detail.get("step")
    message = detail.get("message")
    context = {
        key: value
        for key, value in detail.items()
        if key not in _ENVELOPE_KEYS and key not in _PRIVATE_CONTEXT_KEYS
    }
    # Class, not a `code` attribute: every SQLAlchemy error carries one too.
    if isinstance(exc, (CodedCurationError, CodedIngestionInputError)):
        code = code or exc.code
        for key, value in getattr(exc, "context", {}).items():
            if key not in _PRIVATE_CONTEXT_KEYS:
                context.setdefault(key, value)
    return FailureEnvelope(
        code=str(code) if code else UNCLASSIFIED_FAILURE_CODE,
        message=str(message) if message else str(exc),
        step=step if isinstance(step, str) else getattr(job, "current_step", None),
        context=context,
        job_id=str(job.id),
        data_source_id=str(job.data_source_id),
        attempt=attempt,
        error_type=type(exc).__name__,
        internal_message=str(exc),
    )
