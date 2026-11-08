"""Closed requests, ephemeral results and containment messages for response previews."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.core.payload_limits import SCIENTIFIC_PAYLOAD_BYTES
from app.schemas.common import Closed, ClosedStrict, Digest
from app.schemas.response_input_discovery import ResponseInputStudy
from app.schemas.retained_inputs import ScalarSnapshotContext, ScalarSourceEvidence
from app.schemas.scientific_specs import ScientificSpecV1

PREVIEW_REQUEST_BYTES = 64 * 1024
PREVIEW_PAYLOAD_BYTES = SCIENTIFIC_PAYLOAD_BYTES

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


class PreviewDescriptor(ClosedStrict):
    """Bounded supervisor-to-child startup data, independent of durable response jobs."""

    claim: PreviewClaim
    storage_root: str
    work_address_space_bytes: int = Field(gt=0)
    deadline_monotonic: float = Field(allow_inf_nan=False)


class PreviewChildIdentity(ClosedStrict):
    """Kernel process identity verified before the supervisor sends GO."""

    pid: int = Field(gt=0)
    start_ticks: int = Field(ge=0)


class PreviewChildSuccess(ClosedStrict):
    """A detached child result that still requires containment and authority fencing."""

    outcome: Literal["prepared"] = "prepared"
    preview: ResponsePreview


class PreviewChildFailure(ClosedStrict):
    """A closed refusal that carries no private scientific payload."""

    outcome: Literal["refused"] = "refused"
    code: PreviewFailureCode


PreviewChildReport = Annotated[
    PreviewChildSuccess | PreviewChildFailure, Field(discriminator="outcome")
]
