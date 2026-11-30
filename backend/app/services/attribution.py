"""Safe authorship projections from committed artifact, board and report records."""

from app.models.domain import Artifact, ArtifactVersion, Board, BoardItem, ReportPublication
from app.schemas.artifacts import ArtifactAttribution


def artifact_attribution(
    row: Artifact | ArtifactVersion | Board | BoardItem | ReportPublication,
) -> ArtifactAttribution:
    """Read recorded authorship without resolving credentials or current principal metadata."""
    return ArtifactAttribution.model_validate(row, from_attributes=True)
