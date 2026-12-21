"""The failure state a worker attempt carries across its rollback.

The pipeline records why a step failed with `flush()` only, so the rollback that
discards the attempt's scientific rows discards that record too. An attempt
captures this envelope from the in-memory job before it rolls back and writes the
envelope afterwards, which is the only way the stable code, the failing step and
the safe context survive to the API (#650).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from app.core.attempt_policies import UNCLASSIFIED_FAILURE_CODE, RetryPolicy, policy_for
from app.models.domain import IngestionJob
from app.services.audit_snapshots import WorkerFailureSnapshot
from app.services.curation_errors import CodedCurationError, RemapSupersededError
from app.services.ingestion_pipeline import CodedIngestionInputError

logger = logging.getLogger(__name__)

# Names of the server's own filesystem, not of anything the uploader chose. The
# API strips the same keys from public step details.
PRIVATE_CONTEXT_KEYS = frozenset({"file_path", "checksum"})

# The envelope's own keys inside `error_detail`; everything else there is context
# the failing step supplied.
_ENVELOPE_KEYS = frozenset({"code", "step", "message", "worker_failure"})


@dataclass(frozen=True)
class FailureEnvelope:
    """One attempt's sanitized failure state, independent of any session.

    Attributes:
        code: The stable failure code the retry registry is keyed on.
        message: The failing step's own message.
        step: The step that failed, or the attempt's last known step.
        context: The step's remaining detail, with no server filesystem names.
        job_id: Correlation identity, with `attempt`.
        error_type: The exception class name, for operators reading the row.
        internal_message: The raw exception text, which may name server paths.
    """

    code: str
    message: str
    step: str | None
    context: Mapping[str, object]
    job_id: str
    data_source_id: str
    attempt: int
    error_type: str
    internal_message: str

    def __post_init__(self) -> None:
        """Enforce what the factory establishes, so a second caller cannot skip it.

        Raises:
            ValueError: When the code is empty, the context names a server path, or
                the context would overwrite one of the envelope's own keys.
        """
        if not self.code:
            raise ValueError("A failure envelope needs a stable code")
        leaked = PRIVATE_CONTEXT_KEYS.intersection(self.context)
        if leaked:
            raise ValueError(f"Failure context must not carry {sorted(leaked)}")
        reserved = _ENVELOPE_KEYS.intersection(self.context)
        if reserved:
            # `as_error_detail` splats the context after the code, so a context key
            # named `code` would replace the code the retry registry is keyed on.
            raise ValueError(f"Failure context must not carry {sorted(reserved)}")
        # A caller keeping its own reference to the mapping could otherwise add one
        # of those keys after this check ran.
        object.__setattr__(self, "context", MappingProxyType(dict(self.context)))

    @property
    def policy(self) -> RetryPolicy:
        """Return what this failure code allows the worker and an operator to do."""
        return policy_for(self.code)

    def worker_failure(self) -> WorkerFailureSnapshot:
        """Build the audit-shaped worker failure payload for this attempt."""
        return {
            "code": self.code,
            "error_type": self.error_type,
            "message": self.message,
            "job_id": self.job_id,
            "data_source_id": self.data_source_id,
            "attempt": self.attempt,
        }

    def as_error_detail(self) -> dict[str, object]:
        """Build the durable `IngestionJob.error_detail` for this failure."""
        return {
            "code": self.code,
            "step": self.step,
            "message": self.message,
            **self.context,
            "worker_failure": self.worker_failure(),
        }


def capture_failure_envelope(
    job: IngestionJob,
    exc: Exception,
    *,
    attempt: int,
) -> FailureEnvelope:
    """Read one attempt's failure state off the in-memory job before any rollback.

    The filter over the step's context is shallow; every context the pipeline
    builds is flat.
    """
    detail = job.error_detail if isinstance(job.error_detail, dict) else {}
    code = detail.get("code")
    step = detail.get("step")
    message = detail.get("message")
    context = {
        key: value
        for key, value in detail.items()
        if key not in _ENVELOPE_KEYS and key not in PRIVATE_CONTEXT_KEYS
    }
    if isinstance(exc, (CodedCurationError, CodedIngestionInputError, RemapSupersededError)):
        if code is None or code == "":
            code = exc.code
        for key, value in getattr(exc, "context", {}).items():
            if key not in PRIVATE_CONTEXT_KEYS and key not in _ENVELOPE_KEYS:
                context.setdefault(key, value)
    has_code = code is not None and code != ""
    if not has_code:
        # The registry's default decides what happens next, so an operator needs
        # this line to tell a bug from an input the pipeline refused.
        logger.warning(
            "Ingestion job %s attempt %s failed with no classified code: %s: %s",
            job.id,
            attempt,
            type(exc).__name__,
            exc,
        )
    return FailureEnvelope(
        code=str(code) if has_code else UNCLASSIFIED_FAILURE_CODE,
        message=str(message) if message is not None else str(exc),
        step=step if isinstance(step, str) else getattr(job, "current_step", None),
        context=context,
        job_id=str(job.id),
        data_source_id=str(job.data_source_id),
        attempt=attempt,
        error_type=type(exc).__name__,
        internal_message=str(exc),
    )
