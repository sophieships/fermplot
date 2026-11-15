"""Closed requests, ephemeral results and containment messages for response previews."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import Closed, ClosedStrict, Digest
from app.schemas.rate_interval import RateInterval
from app.schemas.response_input_discovery import ResponseInputStudy
from app.schemas.retained_inputs import ScalarSnapshotContext, ScalarSourceEvidence
from app.schemas.scientific_specs import ScientificSpecV1

PREVIEW_REQUEST_BYTES = 64 * 1024

PreviewFailureCode = Literal[
    "preview_deadline_exceeded",
    "preview_cancelled",
    "preview_runtime_unavailable",
    "preview_input_limit",
    "preview_payload_too_large",
    "preview_busy",
    "preview_authority_revoked",
    "preview_capability_disabled",
    "preview_plan_changed",
    "preview_context_changed",
    "preview_catalogue_changed",
    "preview_containment_unproven",
    "preview_internal_error",
]


class ResponsePreviewRequest(Closed):
    """One explicitly selected run and an unsaved effective scientific specification."""

    run_id: UUID
    spec: ScientificSpecV1


class ResponsePreview(ClosedStrict):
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


class PreviewClaim(ClosedStrict):
    """The sole real admission identity and original deadline sent to a contained child.

    Attributes:
        preview_id: Ephemeral control record the child reports its outcome against.
        admission_id: Preparation admission whose slot this preview occupies.
        token: Fence token every write about this preview must name.
        workspace_id: Workspace whose data the child may read.
        experiment_id: Study the caller named.
        run_id: The single explicitly selected run.
        deadline_at: Absolute deadline counted from admission, never renewed.
    """

    preview_id: UUID
    admission_id: UUID
    token: UUID
    workspace_id: UUID
    experiment_id: UUID
    run_id: UUID
    deadline_at: datetime


class PreviewChildSuccess(ClosedStrict):
    """A detached result that still requires authority fencing."""

    outcome: Literal["prepared"] = "prepared"
    preview: ResponsePreview


class PreviewChildFailure(ClosedStrict):
    """A closed refusal that carries no private scientific payload."""

    outcome: Literal["refused"] = "refused"
    code: PreviewFailureCode
