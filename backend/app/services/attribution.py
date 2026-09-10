"""Safe authorship projections from committed artifact, board and report records."""

from app.models.domain import (
    Artifact, ArtifactVersion, Board, BoardItem, ReportExportRequest, ReportPublication,
)
from app.schemas.artifacts import ArtifactAttribution


def artifact_attribution(
    row: Artifact | ArtifactVersion | Board | BoardItem | ReportExportRequest | ReportPublication,
) -> ArtifactAttribution:
    """Read recorded authorship without resolving credentials or current principal metadata."""
    return ArtifactAttribution(
        principal_id=row.principal_id,
        principal_type=row.principal_type,
        actor_name=row.actor_name,
        credential_kind=row.credential_kind,
    )
