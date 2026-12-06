"""Version lookup for the organization's analysis conventions."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis_conventions import AnalysisConventionVersion


def current_analysis_convention(db: Session) -> AnalysisConventionVersion:
    """Return the latest immutable convention version."""
    return db.scalars(
        select(AnalysisConventionVersion)
        .order_by(AnalysisConventionVersion.version.desc())
        .limit(1)
    ).one()
