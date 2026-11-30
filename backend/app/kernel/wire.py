"""Header names, cache policy and token shapes that the API and its clients share on the wire."""

import re
from uuid import UUID

NO_STORE = {"Cache-Control": "private, no-store"}

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
RECEIPT_ID_HEADER = "Command-Receipt-ID"
REPLAYED_HEADER = "Command-Replayed"
WORKSPACE_ID_HEADER = "X-Workspace-ID"

IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._~:-]{8,128}$")

DELEGATED_SECRET_PREFIX = "fp_"
DELEGATED_SECRET_PATTERN = re.compile(r"^fp_[A-Za-z0-9_-]{43}$")


def versioned_etag(kind: str, object_id: UUID, record_revision: int) -> str:
    """Return the strong ETag ``"<kind>:<id>:<record_revision>"`` for a versioned record."""
    return f'"{kind}:{object_id}:{record_revision}"'
