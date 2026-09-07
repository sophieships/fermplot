"""Where an export reads the frozen publication it renders.

The publication rows belong to the P18 lane. Until they exist no publication is visible:
the lookup answers None for every identity, so every export command is a generic 404 and
no worker ever claims work. P18 replaces ``manifest_source`` with the row read and adds
the foreign key from ``report_export_requests.publication_id``.
"""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy.orm import Session

from app.schemas.report_publication import PublicationManifest

ManifestSource = Callable[[Session, UUID, UUID], PublicationManifest | None]


def _no_publication_rows(db: Session, workspace_id: UUID, publication_id: UUID) -> None:
    return None


manifest_source: ManifestSource = _no_publication_rows


def load_publication_manifest(
    db: Session, workspace_id: UUID, publication_id: UUID
) -> PublicationManifest | None:
    """Return the frozen manifest of one publication this workspace owns, or None."""
    return manifest_source(db, workspace_id, publication_id)
