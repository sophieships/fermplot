"""Closed requests and ephemeral results of response previews."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.common import Closed, ClosedStrict, Digest, ResponseModel
from app.schemas.rate_interval import RateInterval
from app.schemas.response_input_discovery import ResponseInputStudy
from app.schemas.retained_inputs import ScalarSnapshotContext, ScalarSourceEvidence
from app.schemas.scientific_specs import ScientificSpecV1

PREVIEW_REQUEST_BYTES = 64 * 1024


class ResponsePreviewRequest(Closed):
    """One explicitly selected run and an unsaved effective scientific specification."""

    run_id: UUID
    spec: ScientificSpecV1


class BalancePreviewRequest(Closed):
    """A preview request for a balance definition and one selected run."""

    run_id: UUID
    spec: ScientificSpecV2


class UnavailableResponsePreview(BalancePreviewRequest):
    """The definition and reason when a preview has no runnable method."""

    unavailable_reason: Literal["method_not_runnable"]


class ResponsePreview(ClosedStrict, ResponseModel):
    """Uncommitted scalar evidence with real input identities and no domain result IDs.

    Attributes:
        study: Experiment identity with the record and context revisions that were read.
        spec_digest: Canonical digest of the effective spec that was evaluated.
        plan_registration_id: Trusted catalogue plan registration the evaluation consumed.
        input_digest: Digest of the verified source evidence and the selected row count.
        context_digest: Digest of the whole detached snapshot context.
        snapshot: Every identity, interpretation and scalar outcome of the snapshot.
        rate_interval: 95% interval of a rate slope, derived when the preview is released.
        sources: Verified source artifacts, with their real checksums and byte lengths.
    """

    schema_version: Literal[1] = 1
    kind: Literal["response_preview"] = "response_preview"
    committed: Literal[False] = False
    study: ResponseInputStudy
    spec_digest: Digest
    plan_registration_id: UUID
    input_digest: Digest
    context_digest: Digest
    snapshot: ScalarSnapshotContext
    rate_interval: RateInterval | None = Field(default=None, exclude_if=lambda v: v is None)
    sources: tuple[ScalarSourceEvidence, ...] = Field(max_length=1024)
