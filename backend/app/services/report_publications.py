"""Read the immutable publication manifest used by export requests and workers."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ReportPublication
from app.schemas.report_publication import PublicationManifest, parse_manifest


def load_publication_manifest(
    db: Session, workspace_id: UUID, publication_id: UUID
) -> PublicationManifest | None:
    """Return one owned edition's validated frozen manifest, or None if it is hidden.

    Publication pins and the artifact dependency graph carry same-workspace composite
    foreign keys. Resolving the owning edition therefore authorizes its retained chain;
    later archival or source revisions do not remove access to its frozen evidence.
    """
    row = db.scalar(
        select(ReportPublication).where(
            ReportPublication.id == publication_id,
            ReportPublication.workspace_id == workspace_id,
        )
    )
    return None if row is None else parse_manifest(row.manifest)
